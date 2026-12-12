import AppKit
import Charts
import SwiftUI

// MARK: - store

@MainActor @Observable
final class DerotateStore {
    let service: DerotService
    let camera = StageCamera()
    /// The Maps view's own stage (a map or polar view), apart from Derotate's frame / result.
    let mapCamera = StageCamera()
    var mapImage: NSImage?
    var mapImageSize = CGSize.zero

    var folder: String?
    var frames: [DerotFrame] = []
    var systems: [DerotSystem] = []
    var system = ""
    var view = "corrected"
    var outputs = "both"
    var refFraction = 0.5 { didSet { if refFraction != oldValue { Task { await updateLabel() } } } }
    var refLabel = "—"
    var windowMin = 20.0 { didSet { if windowMin != oldValue { scheduleWindowLog() } } }
    var everyMin = 2.0
    var minSharpness = 0.5
    var status = "Open a folder measured with the Measure tab or `derot measure`."
    var error: String?

    var analysis: SessionAnalysisDTO?
    var analysing = false
    var analysisNote = "Open a session to see its analysis"
    var canRate = false
    var rating = 0

    // stage
    var image: NSImage?
    var imageSize = CGSize.zero
    var limb: [[Double]]?
    var fitRect: CGRect?
    var shownFrame: String?
    var resultKinds: [String] = []
    var showRaw = false { didSet { if showRaw != oldValue { Task { await reloadStage() } } } }
    var moons = false { didSet { if moons != oldValue { Task { await reloadStage() } } } }
    var edges = false { didSet { if edges != oldValue { Task { await reloadStage() } } } }
    // rolling batches
    var batchSize = 5
    var batchStep = 1
    var rollingFolder: String?
    /// Outcome for the next step (Process): the folder and image saved last; outcomeGen bumps.
    var outcomeFolder: String?
    var outcomeImage: String?
    var outcomeGen = 0
    var handedGen = -1   // Measure's outcomeGen this tab last loaded
    var rollingDirs: [String] = []   // rolling-N<n>/raw and /conv
    var job: JobState?
    // planet map (cylindrical + polar views) of the whole night
    var mapProj: Set<String> = ["cyl", "north", "south"]
    var mapRes = 0.25
    var mapSource = "conv"
    var mapGrid = true
    var mapBalance = true   // neutral colour in the map PNGs and the globe (the TIFFs keep the stacks' colour)
    var globeBalanced: Bool?
    /// Show the map's newest processed version (`<map>_proc*.tif`, saved in the Process tab)
    /// on the stage and the globe; the original when off or when there is none.
    var mapUseProcessed = true
    var mapHasProcessed = false
    /// Saturn's ring map TIFF (to process in the Process tab), nil without rings.
    var mapRingsTif: String?
    var globeRingsKey: String?
    var mapShown: String?   // the map TIFF on the stage (original or processed)
    var mapPreviews: [String: String] = [:]   // projection -> PNG path
    var mapCoverage: String?
    var mapOutDir: String?
    var mapStatus = "Unrolls every stack in use into one map of the planet."
    /// Venus UV + IR night (its root): "Make map" makes the UV, IR and colour maps.
    var uvirRoot: String?
    var mapKind = "colour"   // colour | UV | IR (Venus UV + IR maps on the stage and the globe)
    var mapKindPreviews: [String: [String: String]] = [:]
    var mapKindTifs: [String: String] = [:]
    /// A colour (UV + IR) picture on the stage.
    var colourOnStage: String?
    /// Projection shown on the stage (nil: a frame or a derotation result is shown; "globe": 3D).
    var mapOnStage: String?
    var mapTif: String?
    // 3D globe + turn animation
    let globe = GlobeModel()
    var globeShading = "limb"
    var globeTurn = "seen"
    var globeFrames = 72
    var globeFps = 24.0
    var globeSize = 600
    var globeFormats: Set<String> = ["webp"]
    var globeWebPQuality = 90   // 1-100 lossy, 101 = lossless
    var globeMargin = 0.12      // empty space each side, fraction of the width
    var globeFiles: [String] = []
    var globeStatus = "Turn the globe on the stage, then export a turn-around animation."
    private var windowLogTask: Task<Void, Never>?
    private var suppressLogs = false
    /// The Process tab's save count the map version was last read for.
    @ObservationIgnored var mapVersionGen: Int?

    let combine: CombineStore
    var showCombine = false

    init(service: DerotService) {
        self.service = service
        combine = CombineStore(service: service)
    }

    var running: Bool { job?.running ?? false }
    var inUse: Int { frames.filter(\.selected).count }
    var hasBoth: Bool { resultKinds.contains("raw") && resultKinds.contains("preview") }

    var base: [String: JSONValue] { ["folder": .string(folder ?? "")] }
    private var choice: [String: JSONValue] {
        base.merging(["ref_fraction": .number(refFraction), "window_min": .number(windowMin)]) { $1 }
    }

    private func apply(_ s: DerotState, keepStatus: Bool = false) {
        frames = s.frames
        systems = s.systems
        if system.isEmpty || !systems.contains(where: { $0.name == system }) { system = s.defaultSystem ?? systems.last?.name ?? "" }
        minSharpness = s.minSharpness
        if !keepStatus { status = s.status }
    }

    // MARK: folder & selection

    func open(_ path: String) async {
        do {
            let s: DerotState = try await service.postJSON("api/derotate/open", ["folder": .string(path)])
            folder = path
            suppressLogs = true
            refFraction = 0.5
            suppressLogs = false
            apply(s)
            analysis = nil
            canRate = false
            rating = 0
            image = nil; limb = nil; resultKinds = []
            await updateLabel()
            if let first = frames.first { await previewFrame(first) }
            if !frames.isEmpty { Task { await analyse() } }
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func toggle(_ tag: String) async {
        guard let f = frames.first(where: { $0.tag == tag }) else {
            status = "\(tag) is not measured, so it cannot be used yet."
            return
        }
        await select(choice.merging(["tag": .string(tag), "included": .bool(!f.selected)]) { $1 })
    }

    func autoSelect() async { await select(base.merging(["auto": .bool(true)]) { $1 }) }

    func setMinSharpness(_ v: Double) async { await select(base.merging(["min_sharpness": .number(v)]) { $1 }) }

    private func select(_ body: [String: JSONValue]) async {
        do {
            let s: DerotState = try await service.postJSON("api/derotate/select", body)
            apply(s)
            if analysis != nil { await refreshAnalysis() }
        } catch { self.error = error.localizedDescription }
    }

    // MARK: reference / window (logged like the Qt tab)

    func updateLabel() async {
        guard folder != nil, !frames.isEmpty else { refLabel = "—"; return }
        struct L: Decodable { let label: String }
        if let l: L = try? await service.getJSON("api/derotate/label", ["folder": folder!, "ref_fraction": String(refFraction)]) {
            refLabel = l.label
        }
    }

    /// Slider released: "reference".
    func referenceReleased() { log("reference") }

    /// The Qt spin box logs on editingFinished; here: 1 s after the last change.
    private func scheduleWindowLog() {
        guard !suppressLogs else { return }
        windowLogTask?.cancel()
        windowLogTask = Task {
            try? await Task.sleep(for: .seconds(1))
            if !Task.isCancelled { log("window") }
        }
    }

    private func log(_ kind: String) {
        guard folder != nil else { return }
        let body = choice.merging(["kind": .string(kind)]) { $1 }
        Task { _ = try? await service.postData("api/derotate/log", body) }
    }

    // MARK: analysis + recommendation

    func analyse() async {
        guard folder != nil, !analysing else { return }
        analysing = true
        analysisNote = "Analysing the session…"
        defer { analysing = false }
        let j = JobState(title: "Analysing the session")
        do {
            try await service.runJob("analyse", params: base, into: j)
            if j.finished == "done", let raw = j.raw {
                analysis = try decode(raw)
            } else {
                analysisNote = "No analysis: \(j.text)"
            }
        } catch { analysisNote = "No analysis: \(error.localizedDescription)" }
    }

    private func refreshAnalysis() async {
        if let a: SessionAnalysisDTO = try? await service.getJSON("api/derotate/analysis", ["folder": folder ?? ""]) {
            analysis = a
        }
    }

    private func decode<T: Decodable>(_ v: JSONValue) throws -> T {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(T.self, from: JSONEncoder().encode(v))
    }

    func applyRecommended(save: Bool) async {
        do {
            let s: DerotState = try await service.postJSON("api/derotate/apply", base.merging(["save": .bool(save)]) { $1 })
            suppressLogs = true
            if let f = s.referenceFraction { refFraction = f }
            if let w = s.windowMin { windowMin = w }
            suppressLogs = false
            apply(s)
            await refreshAnalysis()
        } catch { self.error = error.localizedDescription }
    }

    func derotateRecommended() async {
        await applyRecommended(save: true)
        await run("save")
    }

    func rate(_ n: Int) async {
        struct R: Decodable { let status: String }
        if let r: R = try? await service.postJSON("api/derotate/rate", choice.merging(["rating": .number(Double(n))]) { $1 }) {
            status = r.status
        }
    }

    /// Chart minutes of the current reference (for the shaded window).
    var refMinutes: Double? { analysis.map { $0.frac0Min + refFraction * $0.spanMin } }

    // MARK: stage

    func previewFrame(_ f: DerotFrame) async {
        shownFrame = f.tag
        resultKinds = []
        do {
            async let d = service.frame(f.path)
            async let png = service.preview(f.path, moons: moons, edges: edges)
            let (det, data) = try await (d, png)
            guard shownFrame == f.tag else { return }
            image = NSImage(data: data)
            imageSize = CGSize(width: det.width, height: det.height)
            limb = det.payload.overlay?.limb
            if let m = det.payload.measurement {
                let r = m.eqRadiusPx * (m.target == "saturn" ? 2.5 : 1.3)
                fitRect = CGRect(x: m.centerX - r, y: m.centerY - r, width: 2 * r, height: 2 * r)
            }
            camera.imageSize = imageSize
            camera.show(fitRect)   // the shared zoom, or fit
            status = "Frame \(f.time) UT · \(URL(fileURLWithPath: f.path).lastPathComponent) · score \(f.score)" + (f.why.isEmpty ? "" : " · \(f.why)")
        } catch { self.error = error.localizedDescription }
    }

    func reloadStage() async {
        if !resultKinds.isEmpty { await loadResult() }
        else if let t = shownFrame, let f = frames.first(where: { $0.tag == t }) { await previewFrame(f) }
    }

    private func loadResult() async {
        let kind = (showRaw || !resultKinds.contains("preview")) ? "raw" : "preview"
        if let data = try? await service.getData("api/derotate/result", ["folder": folder ?? "", "kind": kind, "moons": moons ? "1" : "0", "edges": edges ? "1" : "0"]) {
            image = NSImage(data: data)
        }
    }

    // MARK: actions (jobs)

    func run(_ mode: String) async {
        guard folder != nil, !running else { return }
        let titles = ["preview": "Preview", "save": "Save image", "series": "Save series", "rolling": "Save rolling"]
        let j = JobState(title: titles[mode] ?? mode)
        job = j
        do {
            try await service.runJob("derotate", params: choice.merging([
                "mode": .string(mode), "every_min": .number(everyMin), "system": .string(system),
                "view": .string(view), "outputs": .string(outputs),
                "batch_size": .number(Double(batchSize)), "batch_step": .number(Double(batchStep))]) { $1 }, into: j)
            if j.finished == "done", let r = j.raw {
                status = r["status"]?.string ?? "Done"
                let kinds = r["kinds"]?.array.compactMap(\.string) ?? []
                if !kinds.isEmpty {
                    resultKinds = kinds
                    shownFrame = nil
                    limb = nil
                    showRaw = !kinds.contains("preview")
                    if let w = r["width"]?.double, let h = r["height"]?.double { imageSize = CGSize(width: w, height: h); camera.imageSize = imageSize }
                    if let pr = r["planet_rect"], let cx = pr["cx"]?.double, let cy = pr["cy"]?.double, let rr = pr["r"]?.double {
                        fitRect = CGRect(x: cx - rr, y: cy - rr, width: 2 * rr, height: 2 * rr)
                    }
                    await loadResult()
                    camera.show(fitRect)
                }
                if mode == "rolling" {
                    rollingDirs = r["dirs"]?.array.compactMap(\.string) ?? []
                    rollingFolder = r["folder"]?.string
                }
                if mode != "preview" {
                    let paths = r["paths"]?.array.compactMap(\.string) ?? []
                    canRate = !paths.isEmpty
                    rating = 0
                    // hand the result to Process: rolling -> its raw (else conv) folder; otherwise the
                    // last main (raw) image, else the last preview
                    if mode == "rolling", let d = rollingDirs.first {
                        outcomeFolder = d
                        outcomeImage = paths.first { URL(fileURLWithPath: $0).deletingLastPathComponent().path == d }
                    } else if let pick = paths.last(where: { !$0.contains("_derot_preview") }) ?? paths.last {
                        outcomeFolder = URL(fileURLWithPath: pick).deletingLastPathComponent().path
                        outcomeImage = pick
                    }
                    if outcomeFolder != nil { outcomeGen += 1 }
                }
            } else if j.finished == "error" {
                status = "Failed: \(j.text)"
            }
            try? await Task.sleep(for: .seconds(2))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func cancel() {
        guard let j = job, j.running, !j.id.isEmpty else { return }
        Task { try? await service.cancelJob(j.id) }
    }

    func revealRolling() {
        let urls = rollingDirs.isEmpty ? rollingFolder.map { [URL(fileURLWithPath: $0)] } ?? [] : rollingDirs.map { URL(fileURLWithPath: $0) }
        if !urls.isEmpty { NSWorkspace.shared.activateFileViewerSelecting(urls) }
    }
}
