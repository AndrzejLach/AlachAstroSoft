import AppKit
import SwiftUI

// MARK: - models (derot.service.process_api)

struct ProcControl: Decodable, Hashable, Sendable {
    let field: String; let index: Int?; let label: String; let hint: String
    let min: Double; let max: Double; let step: Double; let decimals: Int; let parts: Int
    var when: [String: [String]]? = nil   // shown only when the step's choices match
}
struct ProcChoice: Decodable, Hashable, Sendable { let field: String; let hint: String; let options: [ProcPalette] }
struct PsfCandidate: Decodable, Hashable, Sendable { let name: String; let why: String?; let snr: Double?; let fwhmPx: Double? }
struct PsfInfo: Decodable, Sendable {
    let source: String; let fwhmPx: Double; let ellipticity: Double; let snr: Double; let radiusPx: Int
    let perChannel: Bool; let moons: [String]; let note: String; let candidates: [PsfCandidate]
    var stacks: Int? = nil   // derotated image: source stacks whose moons were co-added
}
struct ProcStep: Decodable, Identifiable, Sendable {
    let key: String; let title: String; let hint: String; let controls: [ProcControl]
    var group: String? = nil
    var choices: [ProcChoice]? = nil
    var id: String { key }
}
struct ProcPalette: Decodable, Hashable, Sendable { let value: String; let label: String }
struct ProcMeta: Decodable, Sendable {
    let steps: [ProcStep]; let builtins: [String]; let palettes: [ProcPalette]; let recipe: JSONValue
    var groups: [String]? = nil
    var neutral: JSONValue? = nil   // every step off, values that leave the image unchanged
}
struct ProcOpen: Decodable, Sendable {
    struct Rect: Decodable, Sendable { let cx: Double; let cy: Double; let r: Double }
    let path: String; let width: Int; let height: Int; let planet: String?; let measured: Bool
    let planetRect: Rect?
    var map: Bool? = nil   // a planet map: the seen part is processed as the planet
    var skipSteps: [String]? = nil   // steps that need a disc with sky (hidden for maps)
}

/// `GET /api/process/histogram`: counts per bin for R, G, B and luminance (decoded snake_case).
struct ProcHistogram: Decodable, Sendable {
    let r: [Int]?; let g: [Int]?; let b: [Int]?; let l: [Int]
    let bins: Int; let clippedBlackPct: Double; let clippedWhitePct: Double
}

/// One slider position in the recipe: step.field[index][part].
struct ProcKey: Hashable, Sendable { let step: String; let field: String; let index: Int?; let part: Int }

extension JSONValue {
    func value(_ k: ProcKey) -> Double? {
        guard var v = self[k.step]?[k.field] else { return nil }
        if let i = k.index { v = v.array.indices.contains(i) ? v.array[i] : .null }
        if case .array(let a) = v { v = a.indices.contains(k.part) ? a[k.part] : .null }
        return v.double
    }

    mutating func set(_ k: ProcKey, _ x: Double) {
        guard case .object(var root) = self, case .object(var st) = root[k.step] ?? .null else { return }
        let newValue: JSONValue = .number(k.field == "iterations" ? x.rounded() : x)
        if let i = k.index, case .array(var arr) = st[k.field] ?? .null, arr.indices.contains(i) {
            if case .array(var inner) = arr[i], inner.indices.contains(k.part) {
                inner[k.part] = newValue
                arr[i] = .array(inner)
            } else {
                arr[i] = newValue
            }
            st[k.field] = .array(arr)
        } else {
            st[k.field] = newValue
        }
        root[k.step] = .object(st)
        self = .object(root)
    }

    mutating func setStep(_ step: String, _ key: String, _ v: JSONValue) {
        guard case .object(var root) = self, case .object(var st) = root[step] ?? .null else { return }
        st[key] = v
        root[step] = .object(st)
        self = .object(root)
    }
}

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
        info?.planetRect.map { CGRect(x: $0.cx - $0.r, y: $0.cy - $0.r, width: 2 * $0.r, height: 2 * $0.r) }
    }
    var shown: NSImage? { showOriginal || result == nil ? original ?? result : result }

    func loadMeta() async {
        guard meta == nil else { return }
        do {
            let m: ProcMeta = try await service.getJSON("api/process/meta", snake: false)
            meta = m
            if case .object(let o) = recipe, o.isEmpty {
                // start neutral: every step off and manual, values that leave the image as it
                // is; Auto runs only when asked (Auto all, a step's Auto box, a built-in recipe)
                var r = m.neutral ?? m.recipe
                for st in m.steps { r.setStep(st.key, "auto", .bool(false)) }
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
            camera.imageSize = CGSize(width: o.width, height: o.height)
            await loadOriginal()
            camera.show(fitRect)   // the shared zoom, or fit
            await render(scale: 1)   // the current values; Auto only on demand
            error = nil
        } catch { self.error = error.localizedDescription }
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
        if !keepManual, let m = meta, !m.steps.contains(where: { recipe[$0.key]?["enabled"]?.bool == true }) {
            for st in m.steps { recipe.setStep(st.key, "enabled", m.recipe[st.key]?["enabled"] ?? .bool(false)) }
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
            if !keepManual { defaults = r.recipe }
            if !r.status.isEmpty { status = r.status }
            if path != nil { await render(scale: 1) }
        } catch { self.error = error.localizedDescription }
    }

    func useBuiltin(_ name: String) async {
        struct R: Decodable { let recipe: JSONValue }
        do {
            let r: R = try await service.getJSON("api/process/builtin", ["name": name], snake: false)
            builtin = name
            recipe = r.recipe
            await autoAll()
            if path == nil { defaults = recipe }
        } catch { self.error = error.localizedDescription }
    }

    func value(_ k: ProcKey) -> Double { recipe.value(k) ?? 0 }
    func defaultValue(_ k: ProcKey) -> Double? { defaults.value(k) }

    /// A slider/field change: the step becomes manual, then a (scaled while dragging) render.
    func edit(_ k: ProcKey, _ v: Double, dragging: Bool) {
        recipe.set(k, v)
        recipe.setStep(k.step, "auto", .bool(false))
        scheduleRender(dragging: dragging)
    }

    func reset(_ k: ProcKey) {
        guard let d = defaultValue(k) else { return }
        edit(k, d, dragging: false)
    }

    func setEnabled(_ step: String, _ on: Bool) {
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
    func scheduleRender(dragging: Bool) {
        guard path != nil else { return }
        renderTask?.cancel()
        if dragging {
            Task { await render(scale: dragScale) }
        } else {
            renderTask = Task {
                try? await Task.sleep(for: .milliseconds(250))
                if !Task.isCancelled { await render(scale: 1) }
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
        status = "Rendering…"
        defer {
            inFlight = false
            rendering = false
            if let s = pendingScale { pendingScale = nil; Task { await render(scale: s) } }
        }
        do {
            let data = try await service.postData("api/process/render", ["path": .string(p), "recipe": recipe, "scale": .number(scale)])
            guard path == p else { return }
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
    }

    // MARK: output

    func saveImage() async {
        struct S: Decodable { let target: String; let status: String }
        guard let p = path else { return }
        do {
            let s: S = try await service.postJSON("api/process/save", ["path": .string(p), "recipe": recipe], snake: false)
            status = s.status
            lastSaved = s.target
            savedGen += 1
        } catch { self.error = error.localizedDescription }
    }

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
            try await service.runJob("process-folder", params: ["folder": .string(f), "recipe": recipe], into: j)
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

// MARK: - view

struct ProcessView: View {
    @Environment(ProcessStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true
    @State private var showAnimation = false

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            List(selection: Binding(get: { store.path }, set: { p in if let p, p != store.path { Task { await store.openImage(p) } } })) {
                Section(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Images") {
                    ForEach(store.files, id: \.self) { f in
                        Label(URL(fileURLWithPath: f).lastPathComponent, systemImage: "photo").tag(f).lineLimit(1)
                    }
                }
            }
            .overlay {
                if store.files.isEmpty {
                    ContentUnavailableView {
                        Label("No images", systemImage: "photo.on.rectangle")
                    } description: {
                        Text("Open an image or a folder of derotated images.")
                    } actions: {
                        Button("Open folder…") { if let d = chooseFolder() { Task { await store.openFolder(d) } } }
                            .buttonStyle(.glassProminent)
                    }
                }
            }
            .navigationSplitViewColumnWidth(min: 220, ideal: 260)
        } detail: {
            ImageStage(image: store.shown, pixelSize: store.camera.imageSize, camera: store.camera, fitRect: store.fitRect) { _ in EmptyView() }
                .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.fitRect).padding(14) }
                .overlay(alignment: .topLeading) {
                    HStack(spacing: 8) {
                        Text(store.showOriginal ? "Original" : "Processed").font(Theme.brand(12, .medium))
                        if store.rendering { ProgressView().controlSize(.mini) }
                    }
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassEffect(.regular, in: .capsule)
                    .padding(14)
                }
                .overlay(alignment: .bottom) {
                    if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
                    else {
                        Text(store.status).font(.callout).lineLimit(1)
                            .padding(.horizontal, 14).padding(.vertical, 8)
                            .glassEffect(.regular, in: .capsule)
                            .padding(.bottom, 18)
                    }
                }
                .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
                .overlay(alignment: .bottomLeading) {
                    if store.showHistogram, let h = store.histogram {
                        HistogramPanel(h: h, original: store.showOriginal).padding(14).padding(.bottom, 44)
                    }
                }
                .inspector(isPresented: $showInspector) {
                    RecipeInspector().inspectorColumnWidth(min: 340, ideal: 400, max: 520)
                }
        }
        .navigationTitle(store.path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Process")
        .navigationSubtitle("recipe \(store.builtin)")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Menu {
                    Button("Open image…") { if let f = chooseFile(types: ["tif", "tiff", "png", "fits", "fit"]) { store.folder = nil; store.files = [f]; Task { await store.openImage(f) } } }
                    Button("Open folder…") { if let d = chooseFolder() { Task { await store.openFolder(d) } } }
                } label: { Label("Open", systemImage: "folder") }
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Menu {
                    ForEach(store.meta?.builtins ?? [], id: \.self) { b in Button(b) { Task { await store.useBuiltin(b) } } }
                    Divider()
                    Button("Load recipe…") { Task { await store.loadRecipe() } }
                    Button("Save recipe…") { Task { await store.saveRecipe() } }
                } label: { Label("Recipe", systemImage: "slider.horizontal.3") }
                Toggle(isOn: $store.showHistogram) { Label("Histogram", systemImage: "chart.bar.xaxis") }
                    .help("R, G, B and luminance histogram of what is shown (sqrt counts)")
                Toggle(isOn: $store.showOriginal) { Label("Show original", systemImage: "rectangle.lefthalf.inset.filled") }
                    .disabled(store.path == nil)
                Button { Task { await store.saveImage() } } label: { Label("Save image", systemImage: "square.and.arrow.down") }
                    .disabled(store.path == nil)
                Button { Task { await store.applyToFolder() } } label: { Label("Apply to folder", systemImage: "square.stack.3d.down.right") }
                    .disabled(store.path == nil || store.job?.running == true)
                Button { showAnimation.toggle(); Task { await store.refreshAnimation() } } label: { Label("Animation", systemImage: "film.stack") }
                    .disabled(store.animFolder == nil)
                    .help("Make an animation of this folder's processed images (after Apply to folder)")
                    .popover(isPresented: $showAnimation, arrowEdge: .bottom) { AnimationPanel().frame(width: 340) }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.autoAll() } } label: { Label("Auto all", systemImage: "wand.and.stars") }
                    .buttonStyle(.glassProminent).tint(Theme.astro)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Recipe", systemImage: "sidebar.trailing") }
            }
        }
        .task {
            await store.loadMeta()
            // load the previous step's outcome: what Derotate saved last, again whenever it changed
            let d = app.derotate
            if let f = d.outcomeFolder, d.outcomeGen != store.handedGen {
                store.handedGen = d.outcomeGen
                await store.openFolder(f, select: d.outcomeImage)
            } else if store.path == nil, let d = app.derotate.folder.map({ $0 + "/derotated" }), d != store.triedFolder,
                      FileManager.default.fileExists(atPath: d) {
                store.triedFolder = d   // once: a folder without images is not listed again on every visit
                await store.openFolder(d)
            }
        }
    }
}

/// R/G/B/luminance curves on a sqrt count scale, with the clipped shares at both ends.
struct HistogramPanel: View {
    let h: ProcHistogram
    var original = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(original ? "Histogram · original" : "Histogram").font(Theme.brand(12, .semibold))
                Spacer()
                Text(String(format: "black %.2f %%  ·  white %.2f %%", h.clippedBlackPct, h.clippedWhitePct))
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(h.clippedWhitePct > 0.5 ? Theme.run : .secondary)
                    .help("Share of pixels clipped to black (luminance; mostly the sky) and to white (any channel; orange above 0.5 %)")
            }
            let series: [([Int], Color)] = [(h.r, Color(hex: 0xFF5A5F)), (h.g, Color(hex: 0x4CD964)), (h.b, Color(hex: 0x4A9DFF))]
                .compactMap { a, c in a.map { ($0, c) } } + [(h.l, Theme.ink)]
            let peak = sqrt(Double(series.flatMap { $0.0.dropFirst().dropLast() }.max() ?? 1))  // ends spike when clipped
            Canvas { ctx, size in
                for (i, (counts, color)) in series.enumerated() {
                    guard counts.count > 1 else { continue }
                    var p = Path()
                    for (k, c) in counts.enumerated() {
                        let x = size.width * CGFloat(k) / CGFloat(counts.count - 1)
                        let y = size.height * (1 - min(1, CGFloat(sqrt(Double(c)) / max(peak, 1))))
                        k == 0 ? p.move(to: CGPoint(x: x, y: y)) : p.addLine(to: CGPoint(x: x, y: y))
                    }
                    let isLum = i == series.count - 1
                    if isLum {
                        var fill = p
                        fill.addLine(to: CGPoint(x: size.width, y: size.height))
                        fill.addLine(to: CGPoint(x: 0, y: size.height))
                        fill.closeSubpath()
                        ctx.fill(fill, with: .color(color.opacity(0.12)))
                    }
                    ctx.stroke(p, with: .color(color.opacity(isLum ? 0.9 : 0.85)), lineWidth: isLum ? 1.4 : 1)
                }
            }
            .frame(height: 96)
        }
        .frame(width: 300)
        .padding(12)
        .glassEffect(.regular, in: RoundedRectangle(cornerRadius: 16))
    }
}

struct RecipeInspector: View {
    @Environment(ProcessStore.self) private var store
    @AppStorage("recipeGroup") private var group = "Clean"

    private var groups: [String] { store.meta?.groups ?? [] }
    private func steps(in g: String) -> [ProcStep] {
        let skip = Set(store.info?.skipSteps ?? [])
        return (store.meta?.steps ?? []).filter { ($0.group ?? "Other") == g && !skip.contains($0.key) }
    }

    var body: some View {
        VStack(spacing: 0) {
            if !groups.isEmpty {
                Picker("Tools", selection: $group) {
                    ForEach(groups, id: \.self) { g in Text(g).tag(g) }
                }
                .pickerStyle(.segmented).labelsHidden()
                .padding(.horizontal, 14).padding(.top, 12).padding(.bottom, 4)
                .help("Tools grouped by what they do. The image is always processed in this order: "
                      + (store.meta?.steps ?? []).map(\.title).joined(separator: " → "))
            }
            Form {
                ForEach(steps(in: groups.contains(group) ? group : groups.first ?? "")) { step in
                    StepSection(step: step)
                }
            }
            .formStyle(.grouped)
        }
    }
}

/// One tool: header (on/off, Auto) and its sliders. Switched off, the sliders stay where they
/// are, dimmed and disabled, so nothing below moves.
struct StepSection: View {
    @Environment(ProcessStore.self) private var store
    let step: ProcStep

    /// Controls that apply to the chosen method/PSF only (e.g. Wiener K only for Wiener).
    private func visible(_ c: ProcControl) -> Bool {
        (c.when ?? [:]).allSatisfy { field, allowed in allowed.contains(store.choice(step.key, field)) }
    }

    var body: some View {
        let on = store.recipe[step.key]?["enabled"]?.bool == true
        Section {
            Group {
                ForEach(step.choices ?? [], id: \.field) { c in
                    Picker(c.field == "psf" ? "PSF" : c.field.capitalized,
                           selection: Binding(get: { store.choice(step.key, c.field) }, set: { store.setChoice(step.key, c.field, $0) })) {
                        ForEach(c.options, id: \.value) { o in Text(o.label).tag(o.value) }
                    }
                    .help(c.hint)
                }
                if step.key == "deconv" { PsfPreview() }
                ForEach(rows(step).filter { visible($0.control) }, id: \.id) { r in
                    ProcSlider(key: r.key, label: r.label, control: r.control)
                }
                if step.key == "color" {
                    Picker("Palette", selection: Binding(get: { store.palette }, set: { store.setPalette($0) })) {
                        ForEach(store.meta?.palettes ?? [], id: \.value) { p in Text(p.label).tag(p.value) }
                        if !(store.meta?.palettes ?? []).contains(where: { $0.value == store.palette }) {
                            Text(URL(fileURLWithPath: store.palette).lastPathComponent).tag(store.palette)
                        }
                    }
                    .help("Colours of the planet by brightness, taken from NASA true-colour images (or a reference image of yours)")
                }
            }
            .disabled(!on)
            .opacity(on ? 1 : 0.4)
        } header: {
            HStack {
                Toggle(step.title, isOn: Binding(get: { on }, set: { store.setEnabled(step.key, $0) }))
                    .toggleStyle(.switch).controlSize(.mini).tint(Theme.astro)
                    .font(Theme.brand(13, .semibold))
                Spacer()
                Toggle("Auto", isOn: Binding(get: { store.recipe[step.key]?["auto"]?.bool ?? false },
                                             set: { store.setAuto(step.key, $0) }))
                    .toggleStyle(.checkbox)
                    .disabled(!on)
                    .help("Auto: settings measured from the image (noise, seeing, S/N). Moving a slider switches it to manual.")
            }
            .help(step.hint)
        }
    }
}

/// One slider per control part, with a unique identity (nested ForEach ids would collide).
struct ProcRow { let id: String; let key: ProcKey; let label: String; let control: ProcControl }

@MainActor func rows(_ step: ProcStep) -> [ProcRow] {
    step.controls.flatMap { c in
        (0..<c.parts).map { part in
            let key = ProcKey(step: step.key, field: c.field, index: c.index, part: part)
            return ProcRow(id: "\(step.key).\(c.field).\(c.index ?? -1).\(part)", key: key,
                           label: c.parts > 1 ? c.label.replacingOccurrences(of: "x/y", with: part == 0 ? "x" : "y") : c.label,
                           control: c)
        }
    }
}

/// One control in one row: name, slider, exact value, reset to the Auto default.
struct ProcSlider: View {
    @Environment(ProcessStore.self) private var store
    let key: ProcKey
    let label: String
    let control: ProcControl

    var body: some View {
        let v = store.value(key)
        let d = store.defaultValue(key)
        HStack(spacing: 10) {
            Text(label).font(.callout).lineLimit(1).truncationMode(.tail)
                .frame(width: 112, alignment: .leading)
            ValueSlider(value: v, range: control.min...control.max, step: control.step, mark: d) { x, editing in
                store.edit(key, x, dragging: editing)   // scaled preview while dragging, full on release
            }
            TextField(label, value: Binding(get: { store.value(key) }, set: { store.edit(key, min(max($0, control.min), control.max), dragging: false) }),
                      format: .number.precision(.fractionLength(control.decimals)))
                .labelsHidden().textFieldStyle(.plain)
                .frame(width: 46).multilineTextAlignment(.trailing).monospacedDigit()
                .font(.callout)
            Button { store.reset(key) } label: { Image(systemName: "arrow.counterclockwise").font(.caption) }
                .buttonStyle(.borderless)
                .opacity(d == nil || d == v ? 0.25 : 1)
                .disabled(d == nil || d == v)
                .help(d.map { "Reset to \(String(format: "%.\(control.decimals)f", $0))" } ?? "Reset")
        }
        .help(control.hint.isEmpty ? label : "\(label): \(control.hint)")
    }
}

/// A slim slider: thin track, fill from zero (signed ranges) or from the start, a tick at the
/// Auto/default value, a round knob. Drag or click to set; double-click jumps to the tick.
struct ValueSlider: View {
    let value: Double
    let range: ClosedRange<Double>
    var step: Double = 0
    var mark: Double?
    let onChange: (Double, Bool) -> Void
    @Environment(\.isEnabled) private var enabled
    private let knob: CGFloat = 14

    private func frac(_ x: Double) -> Double {
        let span = range.upperBound - range.lowerBound
        return span > 0 ? min(max((x - range.lowerBound) / span, 0), 1) : 0
    }
    private func snap(_ x: Double) -> Double {
        let c = min(max(x, range.lowerBound), range.upperBound)
        guard step > 0 else { return c }
        return min(max((c - range.lowerBound) / step, 0).rounded() * step + range.lowerBound, range.upperBound)
    }

    var body: some View {
        GeometryReader { g in
            let w = max(g.size.width - knob, 1)
            let pos = { (x: Double) in CGFloat(frac(x)) * w + knob / 2 }
            let origin = range.lowerBound < 0 && range.upperBound > 0 ? 0.0 : range.lowerBound
            let a = min(pos(origin), pos(value)), b = max(pos(origin), pos(value))
            ZStack(alignment: .leading) {
                Capsule().fill(Color.primary.opacity(0.12))
                    .frame(width: w, height: 4).offset(x: knob / 2)
                Capsule().fill(enabled ? Theme.astro : Color.secondary)
                    .frame(width: max(b - a, 0), height: 4).offset(x: a)
                if let m = mark {
                    Capsule().fill(Color.primary.opacity(0.45))
                        .frame(width: 2, height: 10).offset(x: pos(m) - 1)
                }
                Circle().fill(.white)
                    .overlay(Circle().strokeBorder(Color.black.opacity(0.15), lineWidth: 0.5))
                    .shadow(color: .black.opacity(0.35), radius: 1.5, y: 0.5)
                    .frame(width: knob, height: knob)
                    .offset(x: pos(value) - knob / 2)
            }
            .frame(height: g.size.height)
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { e in
                        onChange(snap(range.lowerBound + Double((e.location.x - knob / 2) / w) * (range.upperBound - range.lowerBound)), true)
                    }
                    .onEnded { e in
                        onChange(snap(range.lowerBound + Double((e.location.x - knob / 2) / w) * (range.upperBound - range.lowerBound)), false)
                    }
            )
            .simultaneousGesture(TapGesture(count: 2).onEnded { if let m = mark { onChange(m, false) } })
        }
        .frame(height: 20)
        .accessibilityElement()
        .accessibilityValue(Text(String(format: "%g", value)))
        .accessibilityAdjustableAction { dir in
            let s = step > 0 ? step : (range.upperBound - range.lowerBound) / 100
            onChange(snap(value + (dir == .increment ? s : -s)), false)
        }
    }
}

/// Animation of the processed images of the open folder: frame rate, reversed sequence, format.
struct AnimationPanel: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Form {
            Section {
                LabeledContent("Processed images") {
                    Text("\(store.animFrames)").monospacedDigit()
                        .foregroundStyle(store.animFrames < 2 ? .orange : .primary)
                }
                if store.animFrames < 2 {
                    Text("Process the folder first (Apply to folder): animations are made from processed images only.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            } header: {
                Text(store.animFolder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Animation")
            }
            Section {
                LabeledContent("Frame rate") {
                    HStack {
                        TextField("fps", value: $store.animFps, format: .number.precision(.fractionLength(0...1)))
                            .labelsHidden().frame(width: 50).multilineTextAlignment(.trailing)
                        Stepper("", value: $store.animFps, in: 1...60, step: 1).labelsHidden()
                        Text("fps").foregroundStyle(.secondary)
                    }
                }
                Toggle("Add reversed sequence at the end", isOn: $store.animReverse)
                    .help("Plays forward, then backward (1 2 3 4 3 2 …), so the loop has no jump")
                Picker("Format", selection: $store.animFormat) {
                    Text("GIF").tag("gif")
                    Text("APNG").tag("apng")
                    Text("WebP").tag("webp")
                    Text("GIF + APNG + WebP").tag("all")
                }
                if store.animFrames >= 2 {
                    let n = store.animReverse && store.animFrames > 2 ? 2 * store.animFrames - 2 : store.animFrames
                    Text("\(n) frames · \(String(format: "%.1f", Double(n) / max(store.animFps, 0.1))) s per loop")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Section {
                Button { Task { await store.makeAnimation() } } label: {
                    Label("Make animation", systemImage: "film.stack").frame(maxWidth: .infinity)
                }
                .buttonStyle(.glassProminent).tint(Theme.astro)
                .disabled(store.animFrames < 2 || store.job?.running == true)
                ForEach(store.animations, id: \.self) { a in
                    HStack {
                        Label(URL(fileURLWithPath: a).lastPathComponent, systemImage: "play.rectangle").lineLimit(1)
                        Spacer()
                        Button("Open") { NSWorkspace.shared.open(URL(fileURLWithPath: a)) }.buttonStyle(.borderless)
                    }
                    .font(.callout)
                }
                if !store.animations.isEmpty {
                    Button("Reveal in Finder", systemImage: "folder") {
                        NSWorkspace.shared.activateFileViewerSelecting(store.animations.map { URL(fileURLWithPath: $0) })
                    }
                }
            }
        }
        .formStyle(.grouped)
    }
}

/// The PSF the deconvolution uses: enlarged kernel, source (which moon), size and shape; the
/// tool tip lists every moon looked at and why it was or was not used.
struct PsfPreview: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        if let i = store.psfInfo {
            HStack(alignment: .top, spacing: 12) {
                Group {
                    if let img = store.psfImage { Image(nsImage: img).interpolation(.none).resizable() }
                    else { Color.black }
                }
                .frame(width: 64, height: 64)
                .clipShape(RoundedRectangle(cornerRadius: 6))
                VStack(alignment: .leading, spacing: 3) {
                    Text(title(i)).font(.callout.weight(.semibold))
                    Text(String(format: "FWHM %.1f px · elongation %.2f", i.fwhmPx, i.ellipticity)
                         + (i.snr > 0 ? String(format: " · S/N %.0f", i.snr) : ""))
                        .font(.caption).foregroundStyle(.secondary).monospacedDigit()
                    if i.perChannel { Text("one PSF per colour channel").font(.caption).foregroundStyle(.secondary) }
                    if !i.note.isEmpty { Text(i.note).font(.caption).foregroundStyle(.orange) }
                }
                Spacer(minLength: 0)
            }
            .help(details(i))
        }
    }

    private func title(_ i: PsfInfo) -> String {
        switch i.source {
        case "moon":
            let on = "Measured on " + i.moons.joined(separator: " + ")
            if let n = i.stacks, n > 0 { return on + " in \(n) stack" + (n == 1 ? "" : "s") }
            return on
        case "file": return "From the PSF image"
        case "moffat": return "Moffat PSF"
        default: return "Gaussian PSF"
        }
    }

    private func details(_ i: PsfInfo) -> String {
        if i.candidates.isEmpty { return "The kernel deconvolution uses (square-root stretch, so the wings show)." }
        if (i.stacks ?? 0) > 0 || i.candidates.count > 8 {
            // derotated image: one line per moon and verdict, with how many stacks
            var order: [String] = []
            var count: [String: Int] = [:]
            for c in i.candidates {
                let key = "\(c.name): " + (c.why.map { $0.replacingOccurrences(of: #"\(S/N \d+.*\)|\(.*px.*\)"#, with: "", options: .regularExpression).trimmingCharacters(in: .whitespaces) } ?? "used")
                if count[key] == nil { order.append(key) }
                count[key, default: 0] += 1
            }
            return "Moons in the source stacks (co-added with the stacking weights):\n"
                + order.map { "• \($0) (\(count[$0]!)×)" }.joined(separator: "\n")
        }
        return "Moons looked at:\n" + i.candidates.map { c in
            "• \(c.name): " + (c.why ?? "used" + (c.snr.map { String(format: " (S/N %.0f)", $0) } ?? ""))
        }.joined(separator: "\n")
    }
}
