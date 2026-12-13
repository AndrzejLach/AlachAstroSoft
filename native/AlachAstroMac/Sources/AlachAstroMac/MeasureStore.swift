import AppKit
import Observation

/// State of the Measure tab. All geometry comes from the service: the outline editor sends
/// edited values and gets exact polylines back; while a request is in flight the last
/// polylines are moved by the (exact) similarity transform of the edit.
@MainActor @Observable
final class MeasureStore {
    let service: DerotService
    let camera = StageCamera()

    var folder: String?
    /// Bumped whenever this step's outcome changes (folder opened, measurements saved), so the
    /// next step (Derotate) picks it up when it is shown.
    var outcomeGen = 0
    var handedGen = -1   // the Stack tab's outcomeGen this tab last loaded
    var frames: [FrameRow] = []
    /// List filter (ux-audit F9): every frame, only those to review, or the hand-fixed ones.
    var filter = "all"
    var shownFrames: [FrameRow] {
        switch filter {
        case "review": frames.filter { $0.status == "review" || $0.id == selection }
        case "manual": frames.filter { $0.status == "manual" || $0.id == selection }
        default: frames
        }
    }
    var reviewCount: Int { frames.filter { $0.status == "review" }.count }

    /// The next (or previous) frame that needs a look, after the selected one, wrapping round.
    func selectReview(forward: Bool = true) {
        let review = frames.indices.filter { frames[$0].status == "review" }
        guard !review.isEmpty else { return }
        let cur = frames.firstIndex { $0.id == selection } ?? -1
        let pick = forward ? (review.first { $0 > cur } ?? review[0]) : (review.last { $0 < cur } ?? review[review.count - 1])
        selection = frames[pick].id
    }
    var selection: FrameRow.ID? { didSet { if selection != oldValue { Task { await load(selection) } } } }
    var status = "Open a night's folder of stacked images."
    var error: String?

    // current frame
    var detail: FrameDetail?
    var image: NSImage?
    var outline: Outline?          // live, possibly edited
    var fitted: Outline?           // what Reset goes back to (as opened, or after auto-fit)
    var base: JSONValue?           // sidecar the edits apply to
    var overlay: Overlay?
    var ranges = Ranges()

    /// Unsaved edits per frame (kept when you move to another frame, like the Qt tab).
    private var drafts: [String: Draft] = [:]
    struct Draft { var base: JSONValue; var outline: Outline; var fitted: Outline; var overlay: Overlay? }
    struct Ranges {
        var x: ClosedRange<Double> = 0...1
        var y: ClosedRange<Double> = 0...1
        var r: ClosedRange<Double> = 1...2
    }

    var showRaw = false { didSet { if showRaw != oldValue { Task { await reloadPreview() } } } }
    var showMoons = false { didSet { if showMoons != oldValue { Task { await reloadPreview() } } } }
    var showEdges = false { didSet { if showEdges != oldValue { Task { await reloadPreview() } } } }
    var showOutline = true
    var job: JobState?
    var busy = false

    private var inFlight = false
    private var pending = false
    private var previewCache: [String: NSImage] = [:]

    init(service: DerotService) { self.service = service }

    var current: FrameRow? { frames.first { $0.id == selection } }
    var isDirty: Bool { selection.map { drafts[$0] != nil } ?? false }
    func hasDraft(_ id: String) -> Bool { drafts[id] != nil }

    /// Planet (and Saturn rings) rectangle in image pixels.
    var planetRect: CGRect? {
        guard let o = outline else { return nil }
        let r = o.eqRadiusPx * (detail?.payload.measurement?.target == "saturn" ? 2.6 : 1.35)
        return CGRect(x: o.centerX - r, y: o.centerY - r, width: 2 * r, height: 2 * r)
    }

    // MARK: loading

    static let accept = OpenAccept(folders: true, types: OpenAccept.images)

    /// The left panel's open control: a folder opens as the night; one image opens its folder
    /// (the service lists folders only) with that image selected, and the folder becomes the session.
    func openInput(_ p: String, app: AppModel) async {
        guard !isDirectory(p) else { await app.openSession(p); return }
        let dir = URL(fileURLWithPath: p).deletingLastPathComponent().path
        await open(dir)
        if let f = frames.first(where: { $0.path == p || $0.raw == p || $0.conv == p }) { selection = f.id }
        await app.session.adopt(dir, by: .measure)
    }

    func open(_ path: String) async {
        folder = path
        error = nil
        drafts = [:]
        previewCache = [:]
        do {
            let s = try await service.session(path)
            frames = s.frames
            outcomeGen += 1
            updateStatus()
            selection = frames.first?.id
        } catch { self.error = error.localizedDescription; status = error.localizedDescription }
    }

    func updateStatus() {
        let measured = frames.filter { $0.status != "unmeasured" }.count
        let pairs = frames.filter(\.paired).count
        let review = reviewCount
        status = "\(frames.count) stacks · \(measured) measured" + (review > 0 ? " · \(review) to review" : "")
            + (pairs > 0 ? " · \(pairs) with a sharpened copy" : "")
    }

    func load(_ id: FrameRow.ID?) async {
        canUndo = false; canRedo = false
        guard let id else { detail = nil; image = nil; outline = nil; overlay = nil; return }
        do {
            let d = try await service.frame(id)
            guard selection == id else { return }
            let sizeChanged = detail.map { $0.width != d.width || $0.height != d.height } ?? true
            detail = d
            if let dr = drafts[id] {
                base = dr.base; outline = dr.outline; fitted = dr.fitted; overlay = dr.overlay
            } else {
                base = d.payload.sidecar; outline = d.payload.measurement?.outline
                fitted = outline; overlay = d.payload.overlay
            }
            setRanges()
            camera.imageSize = CGSize(width: d.width, height: d.height)
            await reloadPreview()
            if sizeChanged || camera.scale == 1 || SharedZoom.scale != nil { camera.show(planetRect) }  // else keep the view
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func setRanges() {
        guard let d = detail else { return }
        let w = Double(d.width), h = Double(d.height)
        let r = outline?.eqRadiusPx ?? min(w, h) / 4
        ranges = Ranges(x: -0.5 * w...1.5 * w, y: -0.5 * h...1.5 * h, r: max(1, 0.5 * r)...(1.6 * r + 10))
    }

    var previewPath: String? {
        guard let c = current else { return selection }
        return showRaw && c.paired ? (c.raw ?? c.path) : c.path
    }

    func reloadPreview() async {
        guard let p = previewPath else { return }
        let key = p + (showEdges ? "#edges" : showMoons ? "#moons" : "")
        if let img = previewCache[key] { image = img; return }
        do {
            let data = try await service.preview(p, moons: showMoons, edges: showEdges)
            guard previewPath == p else { return }
            let img = NSImage(data: data)
            if previewCache.count > 40 { previewCache.removeAll() }
            previewCache[key] = img
            image = img
        } catch { self.error = error.localizedDescription }
    }

    // MARK: editing

    /// Undo of outline edits on the shown frame (⌘Z / ⇧⌘Z); a drag or a key held down is one step.
    @ObservationIgnored private var undoOutlines: [Outline] = []
    @ObservationIgnored private var redoOutlines: [Outline] = []
    @ObservationIgnored private var undoFrame: String?
    @ObservationIgnored private var lastEdit = Date.distantPast
    var canUndo = false
    var canRedo = false

    private func syncUndoFrame() {
        if undoFrame != selection { undoFrame = selection; undoOutlines = []; redoOutlines = [] }
    }

    func undo() {
        syncUndoFrame()
        guard let prev = undoOutlines.popLast(), let cur = outline else { return }
        redoOutlines.append(cur)
        applyOutline(prev)
    }

    func redo() {
        syncUndoFrame()
        guard let next = redoOutlines.popLast(), let cur = outline else { return }
        undoOutlines.append(cur)
        applyOutline(next)
    }

    private func applyOutline(_ o: Outline) {
        outline = o
        lastEdit = .distantPast
        canUndo = !undoOutlines.isEmpty; canRedo = !redoOutlines.isEmpty
        saveDraft()
        requestOutline()
    }

    func edit(_ change: (inout Outline) -> Void) {
        guard var o = outline else { return }
        change(&o)
        guard o != outline else { return }
        syncUndoFrame()
        if Date().timeIntervalSince(lastEdit) > 0.6, let cur = outline {
            undoOutlines.append(cur)
            if undoOutlines.count > 100 { undoOutlines.removeFirst() }
            redoOutlines = []
        }
        lastEdit = Date()
        canUndo = !undoOutlines.isEmpty; canRedo = false
        outline = o
        saveDraft()
        requestOutline()
    }

    func set(_ key: WritableKeyPath<Outline, Double>, _ v: Double) { edit { $0[keyPath: key] = v } }

    func reset(_ key: WritableKeyPath<Outline, Double>) {
        guard let f = fitted else { return }
        set(key, f[keyPath: key])
    }

    func resetOutline() {
        guard let f = fitted else { return }
        edit { $0 = f }
        if let id = selection, outline == fitted, base == detail?.payload.sidecar { drafts[id] = nil }
    }

    private func saveDraft() {
        guard let id = selection, let b = base, let o = outline, let f = fitted else { return }
        drafts[id] = Draft(base: b, outline: o, fitted: f, overlay: overlay)
    }

    /// One request in flight at a time; the latest edit always wins.
    private func requestOutline() {
        if inFlight { pending = true; return }
        guard let b = base, let o = outline else { return }
        inFlight = true
        Task {
            defer {
                inFlight = false
                if pending { pending = false; requestOutline() }
            }
            do {
                let p = try await service.outline(base: b, edits: o)
                if base == b { overlay = p.overlay; saveDraft() }
            } catch { self.error = error.localizedDescription }
        }
    }

    /// The overlay as it should be drawn for the live outline: exact when the service has
    /// answered for these values, otherwise the last answer moved by the edit's similarity
    /// transform (centre shift, radius scale, rotation; a mirror flip waits for the service).
    func transformFor(_ o: Overlay) -> (@Sendable (Double, Double) -> (Double, Double))? {
        guard let cur = outline else { return nil }
        let f = o.for
        if f == cur || f.mirrored != cur.mirrored { return nil }
        let k = cur.eqRadiusPx / f.eqRadiusPx
        let a = -(cur.rotationDeg - f.rotationDeg) * .pi / 180  // +rotation turns points by −Δ
        let (c, s) = (cos(a), sin(a))
        return { x, y in
            let dx = x - f.centerX, dy = y - f.centerY
            return (cur.centerX + k * (c * dx - s * dy), cur.centerY + k * (s * dx + c * dy))
        }
    }

    // MARK: actions

    func acceptAndNext() async {
        guard let id = selection else { return }
        if let b = base, let o = outline {
            do {
                let (row, p) = try await service.save(path: id, base: b, edits: o)
                drafts[id] = nil
                if let i = frames.firstIndex(where: { $0.id == id }) { frames[i] = row }
                outcomeGen += 1
                base = p.sidecar; overlay = p.overlay; fitted = p.measurement?.outline
                updateStatus()
            } catch { self.error = error.localizedDescription; return }
        }
        // next one to review while there are any, else simply the next frame
        if reviewCount > 0 { selectReview() }
        else if let i = frames.firstIndex(where: { $0.id == id }), i + 1 < frames.count {
            selection = frames[i + 1].id
        }
    }

    func autofitCurrent() async {
        guard let id = selection else { return }
        busy = true
        defer { busy = false }
        do {
            let p = try await service.autofit(path: id, hint: outline)
            guard selection == id, let m = p.measurement else { return }
            base = p.sidecar; overlay = p.overlay; outline = m.outline; fitted = m.outline
            setRanges()
            saveDraft()
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func autoMeasureAll() async {
        guard let folder, job == nil || job?.finished != nil else { return }
        do {
            let info = try await service.startJob("measure", params: ["folder": .string(folder)])
            let j = JobState(id: info.id, title: "Auto-measure \(frames.count) stacks")
            job = j
            for try await ev in try await service.events(info.id) {
                if let t = ev.text { j.text = t }
                if let f = ev.fraction { j.fraction = f }
                if ev.terminal { j.finished = ev.kind; j.result = ev.result }
            }
            if j.finished == "done", let r = j.result {
                j.text = "\(r.measured ?? 0) measured, \(r.flagged ?? 0) to review, \(r.failed?.count ?? 0) failed"
                    + (r.orientation.map { " · orientation: \($0)" } ?? "")
                let keep = selection
                drafts = [:]
                previewCache = [:]
                frames = try await service.session(folder).frames
                outcomeGen += 1
                status = j.text
                selection = nil
                selection = keep
            }
            try? await Task.sleep(for: .seconds(4))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func cancelJob() {
        guard let j = job else { return }
        Task { try? await service.cancelJob(j.id) }
    }

    // MARK: keyboard (same keys as the Qt editor)

    func handleKey(_ e: NSEvent) -> Bool {
        if e.modifierFlags.contains(.command) { return false }   // menu / toolbar shortcuts (⌘↓, ⌘Z)
        let step = e.modifierFlags.contains(.shift) ? 1.0 : 0.25
        switch e.keyCode {
        case 123: edit { $0.centerX -= step }; return outline != nil
        case 124: edit { $0.centerX += step }; return outline != nil
        case 126: edit { $0.centerY -= step }; return outline != nil
        case 125: edit { $0.centerY += step }; return outline != nil
        case 36, 76: Task { await acceptAndNext() }; return true
        default: break
        }
        switch e.charactersIgnoringModifiers?.lowercased() {
        case "+", "=": edit { $0.eqRadiusPx += 0.1 }
        case "-": edit { $0.eqRadiusPx -= 0.1 }
        case "[": edit { $0.rotationDeg += 0.5 }
        case "]": edit { $0.rotationDeg -= 0.5 }
        case "m": edit { $0.mirrored.toggle() }
        default: return false
        }
        return outline != nil
    }
}
