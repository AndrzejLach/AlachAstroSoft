import AppKit
import SwiftUI

// MARK: - models (derot.service.process_api)

struct ProcControl: Decodable, Hashable, Sendable {
    let field: String; let index: Int?; let label: String; let hint: String
    let min: Double; let max: Double; let step: Double; let decimals: Int; let parts: Int
}
struct ProcStep: Decodable, Identifiable, Sendable {
    let key: String; let title: String; let hint: String; let controls: [ProcControl]
    var id: String { key }
}
struct ProcPalette: Decodable, Hashable, Sendable { let value: String; let label: String }
struct ProcMeta: Decodable, Sendable {
    let steps: [ProcStep]; let builtins: [String]; let palettes: [ProcPalette]; let recipe: JSONValue
}
struct ProcOpen: Decodable, Sendable {
    struct Rect: Decodable, Sendable { let cx: Double; let cy: Double; let r: Double }
    let path: String; let width: Int; let height: Int; let planet: String?; let measured: Bool
    let planetRect: Rect?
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
    var showHistogram = true
    var status = "Open an image or a folder of derotated images."
    var rendering = false
    var job: JobState?
    var error: String?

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
            if case .object(let o) = recipe, o.isEmpty { recipe = m.recipe; defaults = m.recipe }
        } catch { self.error = error.localizedDescription }
    }

    private func isAuto() -> Bool { (meta?.steps ?? []).contains { recipe[$0.key]?["auto"]?.bool == true } }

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
            camera.fit(fitRect)
            if isAuto() { await autoAll() } else { await render(scale: 1) }
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func openFolder(_ d: String) async {
        struct F: Decodable { let folder: String; let files: [String] }
        do {
            let f: F = try await service.getJSON("api/process/files", ["folder": d], snake: false)
            folder = f.folder
            files = f.files
            if let first = files.first { await openImage(first) }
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

    /// Dragging: render at half size right away (one request at a time, the latest wins).
    /// Otherwise: full size 250 ms after the last change (the Qt tab's timer).
    func scheduleRender(dragging: Bool) {
        guard path != nil else { return }
        renderTask?.cancel()
        if dragging {
            let big = max(info?.width ?? 0, info?.height ?? 0)
            Task { await render(scale: big > 400 ? 0.5 : 1) }
        } else {
            renderTask = Task {
                try? await Task.sleep(for: .milliseconds(250))
                if !Task.isCancelled { await render(scale: 1) }
            }
        }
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
            status = "\(URL(fileURLWithPath: p).lastPathComponent): " + (scale < 1 ? "preview (half size)" : "ready")
            await loadHistogram()
        } catch { self.error = error.localizedDescription }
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
        } catch { self.error = error.localizedDescription }
    }

    func applyToFolder() async {
        guard let f = folder ?? path.map({ URL(fileURLWithPath: $0).deletingLastPathComponent().path }), job?.running != true else { return }
        let j = JobState(title: "Apply to folder")
        job = j
        do {
            try await service.runJob("process-folder", params: ["folder": .string(f), "recipe": recipe], into: j)
            status = j.raw?["status"]?.string ?? j.text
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
            if store.path == nil, let d = app.derotate.folder.map({ $0 + "/derotated" }), FileManager.default.fileExists(atPath: d) {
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

    var body: some View {
        Form {
            ForEach(store.meta?.steps ?? []) { step in
                Section {
                    if store.recipe[step.key]?["enabled"]?.bool == true {
                        ForEach(rows(step), id: \.id) { r in
                            ProcSlider(key: r.key, label: r.label, control: r.control)
                        }
                        if step.key == "color" {
                            Picker("Palette", selection: Binding(get: { store.palette }, set: { store.setPalette($0) })) {
                                ForEach(store.meta?.palettes ?? [], id: \.value) { p in Text(p.label).tag(p.value) }
                                if !(store.meta?.palettes ?? []).contains(where: { $0.value == store.palette }) {
                                    Text(URL(fileURLWithPath: store.palette).lastPathComponent).tag(store.palette)
                                }
                            }
                        }
                    }
                } header: {
                    HStack {
                        Toggle(step.title, isOn: Binding(get: { store.recipe[step.key]?["enabled"]?.bool ?? false },
                                                         set: { store.setEnabled(step.key, $0) }))
                            .toggleStyle(.switch).controlSize(.mini).tint(Theme.astro)
                            .font(Theme.brand(13, .semibold))
                            .help(step.hint)
                        Spacer()
                        Toggle("Auto", isOn: Binding(get: { store.recipe[step.key]?["auto"]?.bool ?? false },
                                                     set: { store.setAuto(step.key, $0) }))
                            .toggleStyle(.checkbox)
                            .disabled(store.recipe[step.key]?["enabled"]?.bool != true)
                    }
                }
            }
        }
        .formStyle(.grouped)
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

/// Slider + exact field + reset to the Auto default (the Qt SliderSpin).
struct ProcSlider: View {
    @Environment(ProcessStore.self) private var store
    let key: ProcKey
    let label: String
    let control: ProcControl
    @State private var dragging = false

    var body: some View {
        let v = store.value(key)
        let d = store.defaultValue(key)
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(label).font(.callout).help(control.hint)
                Spacer()
                TextField(label, value: Binding(get: { store.value(key) }, set: { store.edit(key, min(max($0, control.min), control.max), dragging: false) }),
                          format: .number.precision(.fractionLength(control.decimals)))
                    .labelsHidden().frame(width: 70).multilineTextAlignment(.trailing).monospacedDigit()
                Button { store.reset(key) } label: { Image(systemName: "arrow.counterclockwise") }
                    .buttonStyle(.borderless)
                    .disabled(d == nil || d == v)
                    .help(d.map { "Reset to \(String(format: "%.\(control.decimals)f", $0))" } ?? "Reset")
            }
            Slider(value: Binding(get: { min(max(store.value(key), control.min), control.max) },
                                  set: { store.edit(key, $0, dragging: dragging) }),
                   in: control.min...control.max, step: control.step) { editing in
                dragging = editing
                if !editing { store.scheduleRender(dragging: false) }
            }
            .tint(Theme.astro)
            .controlSize(.small)
        }
    }
}
