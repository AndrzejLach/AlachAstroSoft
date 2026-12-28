import AppKit
import SwiftUI

// MARK: - store

@MainActor @Observable
final class ProcessStore {
    let service: DerotService
    let camera = StageCamera()

    var meta: ProcMeta?
    /// Bumped on every local change, so a slow Auto result never overwrites a newer recipe.
    private(set) var version = 0
    var autoing = false
    var recipe: JSONValue = .object([:]) { didSet { version += 1 } }
    /// Undo / redo of recipe changes (⌘Z / ⇧⌘Z): a slider drag is one step (ux-audit F17).
    @ObservationIgnored var undoStack: [JSONValue] = []
    @ObservationIgnored var redoStack: [JSONValue] = []
    @ObservationIgnored private var lastUndoMark = Date.distantPast
    var canUndo = false
    var canRedo = false

    /// Keep the recipe before a change; changes within a second (one drag) share a step.
    func markUndo(coalesce: Bool = false) {
        if coalesce, Date().timeIntervalSince(lastUndoMark) < 1 { lastUndoMark = Date(); return }
        lastUndoMark = Date()
        undoStack.append(recipe)
        if undoStack.count > 100 { undoStack.removeFirst() }
        redoStack = []
        canUndo = true; canRedo = false
    }

    func undo() {
        guard let r = undoStack.popLast() else { return }
        redoStack.append(recipe)
        recipe = r
        lastUndoMark = .distantPast
        canUndo = !undoStack.isEmpty; canRedo = true
        scheduleRender(dragging: false)
    }

    func redo() {
        guard let r = redoStack.popLast() else { return }
        undoStack.append(recipe)
        recipe = r
        canUndo = true; canRedo = !redoStack.isEmpty
        scheduleRender(dragging: false)
    }

    /// Simple mode: the five sliders over `macroBase` (the recipe Auto made), applied by the service.
    var macros: [String: Double] = [:]
    @ObservationIgnored var macroBase: JSONValue?
    @ObservationIgnored private var macroTask: Task<Void, Never>?

    func macro(_ m: ProcMacro) -> Double { macros[m.key] ?? m.default }

    func setMacro(_ m: ProcMacro, _ v: Double, dragging: Bool) {
        if macroBase == nil { macroBase = recipe }
        markUndo(coalesce: true)
        macros[m.key] = v
        macroTask?.cancel()
        let base = macroBase ?? recipe, values = macros
        macroTask = Task {
            struct R: Decodable { let recipe: JSONValue }
            let body: [String: JSONValue] = ["recipe": base, "macros": .object(values.mapValues { .number($0) })]
            guard let r: R = try? await service.postJSON("api/process/macros", body, snake: false), !Task.isCancelled else { return }
            recipe = keepingFinish(r.recipe)
            scheduleRender(dragging: dragging)
        }
    }

    // MARK: finish (the last touch; Auto, built-in recipes and the simple sliders leave it alone)

    var finishSteps: [String] { meta?.finish_steps ?? [] }
    /// Every step but the finish's: what Auto works on.
    var autoSteps: [ProcStep] { (meta?.steps ?? []).filter { $0.auto != false } }
    /// Nothing for the simple sliders to adjust yet.
    var autoUnused: Bool { !autoSteps.contains { recipe[$0.key]?["enabled"]?.bool == true } }
    var finishOn: Bool { finishSteps.contains { recipe[$0]?["enabled"]?.bool == true } }
    var frameOn: Bool { recipe["frame"]?["enabled"]?.bool == true && info?.map != true }

    private func keepingFinish(_ r: JSONValue) -> JSONValue {
        guard case .object(var o) = r else { return r }
        for k in finishSteps { if let v = recipe[k] { o[k] = v } }
        return .object(o)
    }

    /// The picture before the finish (tone, detail, colours) instead of after it.
    var beforeFinish = false { didSet { if beforeFinish != oldValue { scheduleRender(dragging: false) } } }
    /// The stage shows the framed picture instead of the crop's outline.
    var showFramed = false {
        didSet {
            guard showFramed != oldValue else { return }
            if showFramed { showOriginal = false }
            scheduleRender(dragging: false)
        }
    }
    /// What the picture on the stage is: framed ones have their own size.
    private(set) var framedOnStage = false
    var frameInfo: FrameInfo?
    var histogramBefore: ProcHistogram?
    var finishPresets: [String] = []
    var finishPresetName: String?

    private func loadFrame() async {
        guard let p = path, frameOn else { frameInfo = nil; return }
        do {
            let f: FrameInfo = try await service.postJSON("api/process/frame", ["path": .string(p), "recipe": recipe], snake: false)
            guard path == p else { return }
            let first = frameInfo == nil
            frameInfo = f
            if first, f.enabled, !showFramed, !f.outline.isEmpty {   // just switched on: show the whole crop
                let xs = f.outline.map { $0[0] }, ys = f.outline.map { $0[1] }
                camera.fit(CGRect(x: xs.min()!, y: ys.min()!, width: xs.max()! - xs.min()!, height: ys.max()! - ys.min()!))
            }
        } catch { self.error = error.localizedDescription }
    }

    /// The stage's zoom follows the picture's size when it changes between whole and framed.
    private func setStage(framed: Bool) {
        let size = framed ? CGSize(width: frameInfo?.width ?? 0, height: frameInfo?.height ?? 0)
                          : CGSize(width: info?.width ?? 0, height: info?.height ?? 0)
        guard framed != framedOnStage || camera.imageSize != size else { return }
        framedOnStage = framed
        camera.imageSize = size
        if framed { camera.fit() } else { camera.show(fitRect) }   // back to the shared zoom
    }

    /// ``save`` this tab's settings under a name, ``load`` or ``remove`` a saved preset.
    func finishPreset(_ action: String, _ name: String) async {
        struct R: Decodable { let presets: [String]; let recipe: JSONValue }
        do {
            let r: R = try await service.postJSON("api/process/finish/\(action)", ["name": .string(name), "recipe": recipe], snake: false)
            finishPresets = r.presets
            if action == "load" { markUndo(); recipe = r.recipe; scheduleRender(dragging: false) }
            finishPresetName = action == "remove" ? (finishPresetName == name ? nil : finishPresetName) : name.trimmingCharacters(in: .whitespaces)
        } catch { self.error = error.localizedDescription }
    }

    private static let straight = [0.0, 0.25, 0.5, 0.75, 1.0]
    var curve: (x: [Double], y: [Double]) {
        let t = recipe["finish_tone"]
        let x = t?["curve_x"]?.array.compactMap(\.double) ?? [], y = t?["curve_y"]?.array.compactMap(\.double) ?? []
        return x.count == 5 && y.count == 5 ? (x, y) : (Self.straight, Self.straight)
    }
    var curveIsStraight: Bool { curve.x == Self.straight && curve.y == Self.straight }

    private func setCurve(_ x: [Double], _ y: [Double], dragging: Bool) {
        recipe.setStep("finish_tone", "curve_x", .array(x.map { .number($0) }))
        recipe.setStep("finish_tone", "curve_y", .array(y.map { .number($0) }))
        finishPresetName = nil
        scheduleRender(dragging: dragging)
    }

    /// Between its neighbours; the first point stays at the bottom (black stays black).
    func moveCurvePoint(_ i: Int, x: Double, y: Double, dragging: Bool) {
        var c = curve
        guard c.x.indices.contains(i) else { return }
        markUndo(coalesce: true)
        let gap = 0.02
        let lo = i == 0 ? 0 : c.x[i - 1] + gap, hi = i == 4 ? 1 : c.x[i + 1] - gap
        c.x[i] = min(max(x, lo), max(hi, lo))
        c.y[i] = i == 0 ? 0 : min(max(y, c.y[i - 1]), i == 4 ? 1 : c.y[i + 1])
        setCurve(c.x, c.y, dragging: dragging)
    }

    func straightCurve() { markUndo(); setCurve(Self.straight, Self.straight, dragging: false) }

    /// Wavelets' edge-aware layers, as a switch beside the simple sliders.
    var edgeAware: Bool { choice("wavelets", "layers") != "b3" }

    func setEdgeAware(_ on: Bool) {
        markUndo()
        let v = JSONValue.string(on ? "edge" : "b3")
        macroBase?.setStep("wavelets", "layers", v)   // the sliders start again from the base
        recipe.setStep("wavelets", "layers", v)
        scheduleRender(dragging: false)
    }

    func resetMacros() {
        guard let b = macroBase else { return }
        markUndo()
        macros = [:]
        recipe = keepingFinish(b)
        scheduleRender(dragging: false)
    }

    /// No step on: the picture is the original (the subtitle says so, not "recipe auto").
    var unchanged: Bool {
        guard let m = meta else { return true }
        return !m.steps.contains { recipe[$0.key]?["enabled"]?.bool == true }
    }
    /// "Auto", a built-in's name, or "Custom" once a value was set by hand.
    var recipeName: String {
        guard let m = meta else { return builtin }
        let manual = m.steps.contains { recipe[$0.key]?["enabled"]?.bool == true && recipe[$0.key]?["auto"]?.bool == false }
        return manual ? "custom" : builtin
    }
    var defaults: JSONValue = .object([:])   // what the reset buttons return to
    var builtin = "auto"
    var folder: String?
    var files: [String] = []
    var path: String?
    var info: ProcOpen?
    var result: NSImage?
    var original: NSImage?
    var showOriginal = false {
        didSet {
            if showOriginal && original == nil { Task { await loadOriginal() } }
            if showOriginal { showFramed = false; setStage(framed: false) }
            if showOriginal != oldValue { Task { await loadHistogram() } }
        }
    }
    var histogram: ProcHistogram?
    var psfInfo: PsfInfo?
    var psfImage: NSImage?
    var showHistogram = true
    var status = "Open an image or a folder of derotated images."
    var rendering = false
    var job: JobState?
    var error: String?
    // animation of the processed images of the folder
    var handedGen = -1   // Derotate's outcomeGen this tab last loaded
    var animFps = 8.0
    var animReverse = false
    var animFormat = "gif"   // gif | apng | webp | all
    var animFrames = 0
    var animations: [String] = []
    var animFolder: String? { folder ?? path.map { URL(fileURLWithPath: $0).deletingLastPathComponent().path } }

    private var renderTask: Task<Void, Never>?
    private var inFlight = false
    private var pendingScale: Double?

    init(service: DerotService) { self.service = service }

    var fitRect: CGRect? {
        if framedOnStage { return nil }   // framed: the whole picture is the subject
        return info?.planetRect.map { CGRect(x: $0.cx - $0.r, y: $0.cy - $0.r, width: 2 * $0.r, height: 2 * $0.r) }
    }
    var shown: NSImage? { showOriginal || result == nil ? original ?? result : result }

    func loadMeta() async {
        guard meta == nil else { return }
        do {
            let m: ProcMeta = try await service.getJSON("api/process/meta", snake: false)
            meta = m
            finishPresets = m.finish_presets ?? []
            if case .object(let o) = recipe, o.isEmpty {
                // start neutral: every step off and manual, values that leave the image as it
                // is; Auto runs only when asked (Auto all, a step's Auto box, a built-in recipe)
                var r = m.neutral ?? m.recipe
                for st in m.steps where st.auto != false { r.setStep(st.key, "auto", .bool(false)) }
                recipe = r
                defaults = r
            }
        } catch { self.error = error.localizedDescription }
    }

    // MARK: files

    func openImage(_ p: String) async {
        do {
            let o: ProcOpen = try await service.postJSON("api/process/open", ["path": .string(p)])
            path = p
            info = o
            result = nil
            original = nil
            frameInfo = nil
            framedOnStage = false
            camera.imageSize = CGSize(width: o.width, height: o.height)
            await loadOriginal()
            camera.show(fitRect)   // the shared zoom, or fit
            await render(scale: 1)   // the current values; Auto only on demand
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    static let accept = OpenAccept(folders: true, types: OpenAccept.images)

    /// The left panel's open control: a folder lists its images, one image opens on its own.
    func openInput(_ p: String) async {
        if isDirectory(p) { await openFolder(p); return }
        folder = nil
        files = [p]
        await openImage(p)
    }

    func openFolder(_ d: String, select: String? = nil) async {
        struct F: Decodable { let folder: String; let files: [String] }
        do {
            let f: F = try await service.getJSON("api/process/files", ["folder": d], snake: false)
            folder = f.folder
            files = f.files
            await refreshAnimation()
            if let first = files.first(where: { $0 == select }) ?? files.first { await openImage(first) }
        } catch { self.error = error.localizedDescription }
    }

    private func loadOriginal() async {
        guard let p = path else { return }
        original = (try? await service.getData("api/process/original", ["path": p])).flatMap(NSImage.init(data:))
    }

    // MARK: recipe

    struct AutoResult: Decodable { let recipe: JSONValue; let status: String }

    /// Auto all: fill every auto step from the image (keep_manual: manual steps keep numbers).
    func autoAll(keepManual: Bool = false) async {
        // from a fresh (all off) start, Auto all switches on the usual steps; otherwise it keeps
        // the user's on/off choices
        markUndo()
        if !keepManual, let m = meta, autoUnused {
            for st in autoSteps { recipe.setStep(st.key, "enabled", m.recipe[st.key]?["enabled"] ?? .bool(false)) }
        }
        autoing = true
        defer { autoing = false }
        do {
            var body: [String: JSONValue] = ["recipe": recipe, "keep_manual": .bool(keepManual)]
            if let p = path { body["path"] = .string(p) }
            let v = version
            let r: AutoResult = try await service.postJSON("api/process/auto", body, snake: false)
            guard version == v else { return }  // the recipe changed meanwhile: drop this result
            recipe = r.recipe
            if !keepManual { defaults = r.recipe; macroBase = r.recipe; macros = [:] }
            if !r.status.isEmpty { status = r.status }
            if path != nil { await render(scale: 1) }
        } catch { self.error = error.localizedDescription }
    }

    func useBuiltin(_ name: String) async {
        struct R: Decodable { let recipe: JSONValue }
        do {
            let r: R = try await service.getJSON("api/process/builtin", ["name": name], snake: false)
            builtin = name
            recipe = keepingFinish(r.recipe)
            await autoAll()
            if path == nil { defaults = recipe }
        } catch { self.error = error.localizedDescription }
    }

    func value(_ k: ProcKey) -> Double { recipe.value(k) ?? 0 }
    func defaultValue(_ k: ProcKey) -> Double? { (finishSteps.contains(k.step) ? meta?.neutral ?? defaults : defaults).value(k) }

    /// A slider/field change: the step becomes manual, then a (scaled while dragging) render.
    func edit(_ k: ProcKey, _ v: Double, dragging: Bool) {
        markUndo(coalesce: true)
        recipe.set(k, v)
        recipe.setStep(k.step, "auto", .bool(false))
        if finishSteps.contains(k.step) { finishPresetName = nil }
        scheduleRender(dragging: dragging)
    }

    func reset(_ k: ProcKey) {
        guard let d = defaultValue(k) else { return }
        edit(k, d, dragging: false)
    }

    func setEnabled(_ step: String, _ on: Bool) {
        markUndo()
        recipe.setStep(step, "enabled", .bool(on))
        scheduleRender(dragging: false)
    }

    func setAuto(_ step: String, _ on: Bool) {
        recipe.setStep(step, "auto", .bool(on))
        if on { Task { await autoAll(keepManual: true) } }
    }

    func setPalette(_ v: String) {
        var choice = v
        if v == "file" {
            guard let p = chooseFile(prompt: "Use", types: ["tif", "tiff", "png", "jpg", "jpeg"]) else { return }
            choice = p
        }
        recipe.setStep("color", "palette", .string(choice))
        scheduleRender(dragging: false)
    }

    var palette: String { recipe["color"]?["palette"]?.string ?? "planet" }

    // MARK: rendering

    /// Dragging: render at the stage's size right away (one request at a time, the latest wins).
    /// Otherwise: full size 250 ms after the last change (the Qt tab's timer).
    /// A full render is scheduled but has not started (the self-test waits for it).
    @ObservationIgnored private(set) var renderDue = false

    func scheduleRender(dragging: Bool) {
        guard path != nil else { return }
        renderTask?.cancel()
        if dragging {
            Task { await render(scale: dragScale) }
        } else {
            renderDue = true
            renderTask = Task {
                try? await Task.sleep(for: .milliseconds(250))
                if !Task.isCancelled { renderDue = false; await render(scale: 1) }
            }
        }
    }

    /// Drag previews at about the size the stage shows the image, one pixel per view point (half size at most,
    /// a power of 2 so the service keeps one shrunk copy, never under 300 px): a 2700 px stack fitted into the
    /// stage renders at a quarter (Moon 2026-03-29: 670 -> 170 ms a drag frame); the release renders full size.
    var dragScale: Double {
        let big = max(info?.width ?? 0, info?.height ?? 0)
        guard big > 400 else { return 1 }
        let shown = Double(camera.scale)   // view points per image pixel
        var s = 0.5
        while s > 0.125, s / 2 >= shown, Double(big) * s / 2 >= 300 { s /= 2 }
        return s
    }

    func render(scale: Double) async {
        guard let p = path else { return }
        if inFlight { pendingScale = (pendingScale == 1 || scale == 1) ? 1 : scale; return }
        inFlight = true
        rendering = true
        revealable = nil
        status = "Rendering…"
        defer {
            inFlight = false
            rendering = false
            if let s = pendingScale { pendingScale = nil; Task { await render(scale: s) } }
        }
        do {
            await loadFrame()
            let framed = showFramed && frameOn && frameInfo?.enabled == true
            let data = try await service.postData("api/process/render", [
                "path": .string(p), "recipe": recipe, "scale": .number(scale),
                "finish": .bool(!(beforeFinish && finishOn)), "framed": .bool(framed),
            ])
            guard path == p else { return }
            if !showOriginal { setStage(framed: framed) }
            result = NSImage(data: data)
            status = "\(URL(fileURLWithPath: p).lastPathComponent): " + (scale < 1 ? "preview (\(Int((scale * 100).rounded())) %)" : "ready")
            await loadHistogram()
            if scale == 1 { await loadPsf() }
        } catch { self.error = error.localizedDescription }
    }

    /// The deconvolution PSF in use (moon, file, Gaussian or Moffat) and where it came from.
    func loadPsf() async {
        struct R: Decodable { let info: PsfInfo; let png: String }
        guard let p = path, recipe["deconv"]?["enabled"]?.bool == true else { psfInfo = nil; psfImage = nil; return }
        if let r: R = try? await service.postJSON("api/process/psf", ["path": .string(p), "recipe": recipe]), path == p {
            psfInfo = r.info
            psfImage = Data(base64Encoded: r.png).flatMap(NSImage.init(data:))
        }
    }

    /// A text choice of a step (deconvolution method, PSF source).
    func choice(_ step: String, _ field: String) -> String { recipe[step]?[field]?.string ?? "" }

    func setChoice(_ step: String, _ field: String, _ v: String) {
        if step == "deconv", field == "psf", v == "file" {
            guard let f = chooseFile(prompt: "Use as PSF", types: ["tif", "tiff", "png", "fits", "fit"]) else { return }
            recipe.setStep("deconv", "psf_file", .string(f))
        }
        recipe.setStep(step, field, .string(v))
        if finishSteps.contains(step) { finishPresetName = nil }
        // Auto on: re-measure (iterations, damping follow the PSF); else render these numbers
        if recipe[step]?["auto"]?.bool == true { Task { await autoAll(keepManual: true) } }
        else { scheduleRender(dragging: false) }
    }

    /// The histogram of what is on screen: the last render, or the original.
    func loadHistogram() async {
        guard let p = path else { histogram = nil; return }
        let which = showOriginal ? "original" : "result"
        if let h: ProcHistogram = try? await service.getJSON("api/process/histogram", ["path": p, "which": which, "bins": "256"]) {
            if path == p { histogram = h }
        }
        if recipe["finish_tone"]?["enabled"]?.bool == true,   // behind the tone curve
           let b: ProcHistogram = try? await service.getJSON("api/process/histogram", ["path": p, "which": "before", "bins": "128"]) {
            if path == p { histogramBefore = b }
        }
    }

    // MARK: output

    /// What Save and Apply to folder write, and where (nil: beside the image). Remembered;
    /// automated runs neither read nor change the user's choice.
    static let saveFormats = [("tif,png", "TIFF + PNG"), ("tif", "TIFF"), ("png", "PNG"), ("jpg", "JPEG")]
    var saveFormat = AppModel.automated ? "tif,png" : UserDefaults.standard.string(forKey: "process.saveFormat") ?? "tif,png" {
        didSet { if !AppModel.automated { UserDefaults.standard.set(saveFormat, forKey: "process.saveFormat") } }
    }
    var saveFolder: String? = AppModel.automated ? nil : UserDefaults.standard.string(forKey: "process.saveFolder") {
        didSet { if !AppModel.automated { UserDefaults.standard.set(saveFolder, forKey: "process.saveFolder") } }
    }
    func pickSaveFolder() { if let d = chooseFolder(prompt: "Save here") { saveFolder = d } }
    private var destination: [String: JSONValue] {
        ["formats": .string(saveFormat)].merging(saveFolder.map { ["save_to": .string($0)] } ?? [:]) { a, _ in a }
    }

    func saveImage() async {
        struct S: Decodable { let target: String; let status: String; let beside: Bool }
        guard let p = path else { return }
        do {
            let s: S = try await service.postJSON("api/process/save", ["path": .string(p), "recipe": recipe].merging(destination) { a, _ in a }, snake: false)
            status = s.status
            // the Simulation tab reads TIFF and PNG, and finds the measurement beside the image
            if s.beside, !s.target.hasSuffix(".jpg") { lastSaved = s.target }
            revealable = s.target
            savedGen += 1
        } catch { self.error = error.localizedDescription }
    }

    /// Export…: the full-size picture with the current recipe, where and in the format the user chooses.
    func exportImage() async {
        guard let p = path else { return }
        let stem = (URL(fileURLWithPath: p).lastPathComponent as NSString).deletingPathExtension
        guard let target = chooseSave(name: stem + "_export", types: ["tif", "png", "jpg"]) else { return }
        await export(to: target)
    }

    func export(to target: String) async {
        struct S: Decodable { let target: String; let status: String }
        guard let p = path else { return }
        do {
            let s: S = try await service.postJSON("api/process/export", ["path": .string(p), "recipe": recipe, "target": .string(target)], snake: false)
            status = s.status
            revealable = s.target
        } catch { self.error = error.localizedDescription }
    }

    /// The file Save image or Export… wrote last: the status line offers it in Finder until the next change.
    var revealable: String?

    /// The image Save image wrote last (the Simulation tab opens it).
    var lastSaved: String?

    /// Bumped whenever this tab writes processed images (Save image, Apply to folder): the
    /// Derotate tab's map then looks for a processed version again.
    var savedGen = 0
    /// The Derotate folder's derotated/ last opened on its own (tried once per folder).
    @ObservationIgnored var triedFolder: String?

    func applyToFolder() async {
        guard let f = folder ?? path.map({ URL(fileURLWithPath: $0).deletingLastPathComponent().path }), job?.running != true else { return }
        let j = JobState(title: "Apply to folder")
        job = j
        do {
            try await service.runJob("process-folder", params: ["folder": .string(f), "recipe": recipe].merging(destination) { a, _ in a }, into: j)
            status = j.raw?["status"]?.string ?? j.text
            if j.finished == "done" { savedGen += 1 }
            await refreshAnimation()
            try? await Task.sleep(for: .seconds(2))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    // MARK: animation

    /// How many processed images the folder holds, and the animations made so far.
    func refreshAnimation() async {
        struct A: Decodable { let frames: Int; let animations: [String] }
        guard let f = animFolder, let a: A = try? await service.getJSON("api/process/animation", ["folder": f], snake: false) else {
            animFrames = 0; animations = []; return
        }
        animFrames = a.frames
        animations = a.animations
    }

    /// Animation of the processed images (*_proc) of the folder, into <folder>/animation/.
    func makeAnimation() async {
        guard let f = animFolder, job?.running != true else { return }
        let formats: [JSONValue] = (animFormat == "all" ? ["apng", "gif", "webp"] : [animFormat]).map { .string($0) }
        let j = JobState(title: "Animation")
        job = j
        do {
            try await service.runJob("animate", params: [
                "folder": .string(f), "formats": .array(formats), "fps": .number(animFps), "reverse": .bool(animReverse),
            ], into: j)
            if j.finished == "done" { status = j.raw?["status"]?.string ?? j.text }
            else if j.finished == "error" { error = j.text }
            await refreshAnimation()
            try? await Task.sleep(for: .seconds(2))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func saveRecipe() async {
        guard let file = chooseSave(name: "recipe.json", types: ["json"]) else { return }
        _ = try? await service.postData("api/process/recipe/save", ["file": .string(file), "recipe": recipe])
        status = "Saved recipe \(URL(fileURLWithPath: file).lastPathComponent)"
    }

    func loadRecipe(_ file: String? = nil) async {
        struct R: Decodable { let recipe: JSONValue }
        guard let f = file ?? chooseFile(prompt: "Load", types: ["json"]) else { return }
        do {
            let r: R = try await service.postJSON("api/process/recipe/load", ["file": .string(f)], snake: false)
            recipe = r.recipe
            await autoAll(keepManual: true)
        } catch { self.error = error.localizedDescription }
    }

    func cancel() {
        guard let j = job, j.running, !j.id.isEmpty else { return }
        Task { try? await service.cancelJob(j.id) }
    }
}
