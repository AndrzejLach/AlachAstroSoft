import AppKit
import Charts
import SwiftUI

// MARK: - model

struct StackAPGrid: Decodable, Hashable, Sendable {
    let size: Int; let spacing: Int; let count: Int; let centres: [[Int]]
    let sizes: [Int]?  // per centre, when the stack laid several AP sizes (absent = all `size`)

    /// Box size of AP `i`.
    func size(of i: Int) -> Int { sizes.map { i < $0.count ? $0[i] : size } ?? size }
    /// The AP sizes, smallest first, with how many APs each.
    var levels: [(size: Int, count: Int)] {
        guard let sizes, !sizes.isEmpty else { return [(size, count)] }
        return Dictionary(grouping: sizes, by: { $0 }).map { ($0.key, $0.value.count) }.sorted { $0.size < $1.size }
    }
}
struct StackOutput: Decodable, Hashable, Sendable {
    let raw: String?; let conv: String?; let apGrid: StackAPGrid?; let seconds: Double?
    let framesPerS: Double?; let drizzle: Double?; let crop: Int?; let frames: Int?; let midUtc: String?
}
struct StackCapture: Decodable, Identifiable, Hashable, Sendable {
    let path: String; let name: String; let sizeGb: Double
    let ingested: Bool; let graded: Bool
    let frames: Int?; let used: Int?; let rejected: [String: Int]?; let crop: Int?
    let width: Int?; let height: Int?; let times: String?
    let kept: Int?; let keepPct: Double?; let keepReason: String?; let curve: [Double]?; let midUtc: String?
    let stack: StackOutput?
    var id: String { path }
}

@MainActor @Observable
final class StackStore {
    let service: DerotService
    let camera = StageCamera()
    var folder: String?
    var captures: [StackCapture] = []
    var selection: String?
    var image: NSImage?
    var imageSize: CGSize = .zero
    var showStack = true
    /// The stage shows the capture's frames, one at a time, with the slider under it.
    private(set) var browsing = false
    let video: VideoPreview
    /// What the stage shows.
    enum Show: String { case stack, best, frames }
    var show: Show { browsing ? .frames : showStack && selected?.stack != nil ? .stack : .best }
    var showAPs = true
    /// Frames to stack: the rules, any percentage or any frame count (service "keep": "12.5%" / "800").
    enum KeepMode: String, CaseIterable, Identifiable {
        case rules, percent, frames
        var id: String { rawValue }
        var title: String { switch self { case .rules: "Rules"; case .percent: "Percent"; case .frames: "Frames" } }
    }
    var keepMode: KeepMode = .rules
    var keepPct = 25.0        // 0.1...100, any value
    var keepFrames = 1000     // >= 1
    /// The keep text sent to the service; nil = the stack rules.
    var keepParam: String? {
        switch keepMode {
        case .rules: nil
        case .percent: String(format: "%g%%", (min(max(keepPct, 0.1), 100) * 100).rounded() / 100)
        case .frames: String(max(keepFrames, 1))
        }
    }
    /// Frames the current choice keeps from a capture with `used` usable frames (nil for the rules).
    func keptEstimate(used: Int) -> Int? {
        switch keepMode {
        case .rules: nil
        case .percent: min(used, max(1, Int((Double(used) * min(max(keepPct, 0.1), 100) / 100).rounded())))
        case .frames: min(used, max(keepFrames, 1))
        }
    }
    var apSize = 0            // 0 = auto
    var drizzle = 1.0
    var conv = true
    var status = "Open a folder of SER/AVI captures."
    var job: JobState?
    var error: String?
    /// Outcome for the next step (Measure): the stacks folder, bumped when stacking finishes.
    var outcomeFolder: String?
    var outcomeGen = 0

    init(service: DerotService) { self.service = service; video = VideoPreview(service: service) }

    func setShow(_ s: Show) async {
        browsing = s == .frames
        if !browsing { showStack = s == .stack; video.pause() }
        await loadImage()
    }

    var selected: StackCapture? { captures.first { $0.path == selection } }

    func open(_ d: String) async {
        struct R: Decodable { let folder: String; let selected: String?; let captures: [StackCapture] }
        do {
            let r: R = try await service.getJSON("api/stack/captures", ["folder": d])
            folder = r.folder
            captures = r.captures
            if let s = r.selected { selection = s }
            if selection == nil || !captures.contains(where: { $0.path == selection }) { selection = captures.first?.path }
            status = captures.isEmpty ? "No SER/AVI captures in this folder." : "\(captures.count) captures"
            await loadImage()
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func refresh() async { if let f = folder { await open(f) } }

    func select(_ p: String?) async {
        selection = p
        await loadImage()
    }

    /// The stack when there is one (and it is asked for), else the best frame.
    func loadImage() async {
        guard let c = selected else { image = nil; await video.open(nil); return }
        if browsing { await video.open(c.path); return }
        do {
            let data: Data
            if showStack, c.stack != nil {
                data = try await service.getData("api/stack/result", ["path": c.path, "kind": "raw"])
            } else {
                data = try await service.getData("api/stack/frame", ["path": c.path])
            }
            guard selection == c.path, let img = NSImage(data: data) else { return }
            image = img
            let rep = img.representations.first
            imageSize = CGSize(width: rep?.pixelsWide ?? Int(img.size.width), height: rep?.pixelsHigh ?? Int(img.size.height))
            camera.imageSize = imageSize
            camera.show(CGRect(x: imageSize.width * 0.1, y: imageSize.height * 0.1, width: imageSize.width * 0.8, height: imageSize.height * 0.8))
        } catch { self.error = error.localizedDescription }
    }

    /// Ingest + grade (analyse) or the whole stack, for the given captures.
    func run(_ paths: [String], analyseOnly: Bool) async {
        guard !paths.isEmpty, job?.running != true else { return }
        let j = JobState(title: analyseOnly ? "Analyse \(paths.count) captures" : "Stack \(paths.count) captures")
        job = j
        var params: [String: JSONValue] = [
            "captures": .array(paths.map { .string($0) }), "analyse_only": .bool(analyseOnly),
            "drizzle": .number(drizzle), "conv": .bool(conv),
        ]
        if let k = keepParam { params["keep"] = .string(k) }
        if apSize > 0 { params["ap_size"] = .number(Double(apSize)) }
        do {
            try await service.runJob("stack", params: params, into: j)
            status = j.raw?["status"]?.string ?? j.text
            if j.finished == "error" { error = j.text }
            if !analyseOnly, j.finished == "done", let f = j.raw?["folder"]?.string {
                outcomeFolder = f   // Measure picks the stacks up (AS_P<pct> / AS_F<n> inside)
                outcomeGen += 1
            }
            await refresh()
            try? await Task.sleep(for: .seconds(2))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func cancel() {
        guard let j = job, j.running, !j.id.isEmpty else { return }
        Task { try? await service.cancelJob(j.id) }
    }
}

// MARK: - view

struct StackView: View {
    @Environment(StackStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true
    static let accept = OpenAccept(folders: true, types: OpenAccept.captures)

    /// The ticked captures: what Analyse and Stack work on.
    private var ticked: [String] { app.session.ticked(store.captures.map(\.path)) }
    private var stackTitle: String {
        let n = ticked.count, all = store.captures.count
        return all <= 1 ? "Stack" : n == all ? "Stack all \(all)" : "Stack \(n) of \(all)"
    }

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            List(selection: Binding(get: { store.selection }, set: { p in Task { await store.select(p) } })) {
                Section {
                    ForEach(store.captures) { c in
                        HStack(spacing: 8) {
                            if store.captures.count > 1 { CaptureTick(path: c.path, name: c.name).labelsHidden() }
                            CaptureRow(c: c)
                        }
                        .tag(c.path)
                    }
                } header: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Captures")
                        if store.captures.count > 1 { CaptureTickBar(paths: store.captures.map(\.path)) }
                    }
                }
            }
            .overlay {
                if store.captures.isEmpty {
                    ContentUnavailableView {
                        Label("No captures", systemImage: "film")
                    } description: {
                        Text("Open a night's folder of SER/AVI captures. Stacking replaces PIPP + AutoStakkert!3.")
                    } actions: {
                        Button("Open…") { if let p = StackView.accept.choose(prompt: "Open") { Task { await app.openSession(p) } } }
                            .buttonStyle(.glassProminent).alachTint()
                    }
                }
            }
            .sidebarTop {
                OpenControl(title: "Open captures…", accept: Self.accept, current: store.folder,
                            hint: "A night's folder of SER/AVI captures, or one capture. You can also drop it on this panel.") { p in
                    Task { await app.openSession(p) }
                }
            }
            .openDrop(Self.accept) { p in Task { await app.openSession(p) } }
            .sidebarColumn()
        } detail: {
            VStack(spacing: 0) {
                Group {
                    if store.browsing {
                        VideoStage(video: store.video)
                    } else {
                        ImageStage(image: store.image, pixelSize: store.imageSize, camera: store.camera, fitRect: nil) { cam in
                            if store.showAPs, store.showStack, let g = store.selected?.stack?.apGrid {
                                APOverlay(grid: g, camera: cam, scale: store.selected?.stack?.drizzle ?? 1)
                            }
                        }
                        .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: nil).padding(14) }
                    }
                }
                .overlay(alignment: .topLeading) {
                    if store.selected != nil {
                        Picker("Show", selection: Binding(get: { store.show }, set: { v in Task { await store.setShow(v) } })) {
                            if store.selected?.stack != nil { Text("Stack").tag(StackStore.Show.stack) }
                            Text("Best frame").tag(StackStore.Show.best)
                            Text("All frames").tag(StackStore.Show.frames)
                        }
                        .pickerStyle(.segmented).labelsHidden().fixedSize()
                        .hint("Show", "The finished stack, the best frame, or every frame of the capture with a slider.")
                        .padding(14)
                    }
                }
                .overlay(alignment: .bottom) {
                    if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
                    else {
                        Text(store.status).font(.callout).lineLimit(1)
                            .padding(.horizontal, 14).padding(.vertical, 8)
                            .glassEffect(.regular, in: .capsule).padding(.bottom, 18)
                    }
                }
                .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
                if store.browsing { FrameBar(video: store.video) }
                if let c = store.selected, let curve = c.curve, !curve.isEmpty {
                    QualityCurve(curve: curve, keepPct: c.keepPct ?? 0, reason: c.keepReason ?? "")
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("Frame quality, best to worst")
                        .accessibilityValue("\(curve.count) frames; keeping the best \(Int((c.keepPct ?? 0).rounded())) percent. \(c.keepReason ?? "")")
                        .frame(height: 150)
                        .padding(.horizontal, 16).padding(.vertical, 10)
                }
            }
            .viewBar(.stack) { p in Task { await store.open(p) } }
            .inspector(isPresented: $showInspector) {
                StackInspector().inspectorColumn()
            }
        }
        .navigationTitle(store.selected?.name ?? "Stack")
        .task(id: app.session.rev) {
            // the session's captures (folder, or the single SER/AVI it was opened with)
            if let f = app.session.take(.stack), f != store.folder, f != store.selection { await store.open(f) }
        }
        .navigationSubtitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Toggle(isOn: $store.showAPs) { Label("AP grid", systemImage: "square.grid.3x3") }
                    .hint("Alignment points of the stack")
                    .disabled(store.show != .stack)
                Button { Task { await store.run(ticked, analyseOnly: true) } } label: {
                    Label("Analyse", systemImage: "waveform.path.ecg")
                }
                .hint("Analyse", "Find the planet, reject bad frames and grade every frame of the ticked captures (no stacking yet).")
                .disabled(ticked.isEmpty || store.job?.running == true)
                Button { if let p = store.selection { Task { await store.run([p], analyseOnly: false) } } } label: {
                    Label("Stack selected", systemImage: "square.stack.3d.down.right")
                }
                .hint("Stack selected", "Stack only the highlighted capture, whatever is ticked.")
                .disabled(store.selection == nil || store.job?.running == true)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.run(ticked, analyseOnly: false) } } label: {
                    Label(stackTitle, systemImage: "square.stack.3d.up.fill")
                }
                .labelStyle(.titleAndIcon)
                .hint("Stack", "Stack the ticked captures.")
                .buttonStyle(.glassProminent).tint(Theme.astro)
                .disabled(ticked.isEmpty || store.job?.running == true)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Settings", systemImage: "sidebar.trailing") }
                    .hint("Settings", "Show or hide the panel on the right.")
            }
        }
    }
}

/// The capture's frames on their own stage (own camera: a frame and the stack differ in size).
private struct VideoStage: View {
    let video: VideoPreview

    var body: some View {
        ImageStage(image: video.image, pixelSize: video.imageSize, camera: video.camera, fitRect: nil,
                   handlers: video.handlers) { _ in }
            .overlay(alignment: .topTrailing) { ZoomControls(camera: video.camera, fitRect: nil).padding(14) }
            .overlay {
                if video.loading { ProgressView("Opening the capture…").foregroundStyle(.white) }
            }
            .overlay(alignment: .top) {
                if let e = video.error { ErrorBanner(text: e) { Task { await video.open(video.path) } } }
            }
            .onDisappear { video.pause() }
    }
}

/// One capture: name, frames, a quality sparkline, its status.
struct CaptureRow: View {
    let c: StackCapture

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(c.name).lineLimit(1).font(.callout.weight(.medium))
                Spacer()
                Image(systemName: c.stack != nil ? "checkmark.circle.fill" : c.graded ? "chart.line.downtrend.xyaxis" : "circle.dashed")
                    .foregroundStyle(c.stack != nil ? Theme.ink : .secondary)
                    .hint(c.stack != nil ? "Stacked" : c.graded ? "Analysed" : "Not analysed yet")
            }
            HStack(spacing: 8) {
                if let used = c.used, let frames = c.frames {
                    Text("\(used)/\(frames) frames").font(.caption).foregroundStyle(.secondary).monospacedDigit()
                } else {
                    Text(String(format: "%.1f GB", c.sizeGb)).font(.caption).foregroundStyle(.secondary)
                }
                if let kept = c.kept { Text("keep \(kept)").font(.caption).foregroundStyle(.secondary).monospacedDigit() }
                Spacer()
                if let curve = c.curve, curve.count > 1 { Sparkline(values: curve).frame(width: 70, height: 16) }
            }
        }
        .padding(.vertical, 2)
        .hint(rejectionText)
    }

    private var rejectionText: String {
        guard let r = c.rejected, !r.isEmpty else { return c.name }
        return "Rejected frames:\n" + r.sorted { $0.key < $1.key }.map { "• \($0.key): \($0.value)" }.joined(separator: "\n")
    }
}

struct Sparkline: View {
    let values: [Double]
    var body: some View {
        Canvas { ctx, size in
            guard values.count > 1 else { return }
            var p = Path()
            for (i, v) in values.enumerated() {
                let x = size.width * CGFloat(i) / CGFloat(values.count - 1)
                let y = size.height * (1 - CGFloat(v / 100))
                if i == 0 { p.move(to: CGPoint(x: x, y: y)) } else { p.addLine(to: CGPoint(x: x, y: y)) }
            }
            ctx.stroke(p, with: .color(Theme.ink.opacity(0.85)), lineWidth: 1.2)
        }
    }
}

/// The capture's quality curve (frames sorted best first) with the kept share marked.
struct QualityCurve: View {
    let curve: [Double]
    let keepPct: Double
    let reason: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Quality curve").font(.caption.weight(.semibold))
                Spacer()
                Text(String(format: "keep %@ %% · %@", keepPct.formatted(.number.precision(.fractionLength(0...1))), reason)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Chart {
                ForEach(Array(curve.enumerated()), id: \.offset) { i, v in
                    AreaMark(x: .value("Frames %", 100.0 * Double(i) / Double(max(curve.count - 1, 1))), y: .value("Quality", v))
                        .foregroundStyle(Theme.astro.opacity(0.1))
                    LineMark(x: .value("Frames %", 100.0 * Double(i) / Double(max(curve.count - 1, 1))), y: .value("Quality", v))
                        .foregroundStyle(Theme.astro)
                }
                RuleMark(x: .value("Keep", keepPct)).foregroundStyle(Theme.astro).lineStyle(StrokeStyle(lineWidth: 1.5, dash: [4, 3]))
            }
            .chartXAxisLabel("frames, best first (%)")
            .chartYScale(domain: 0...100)
        }
        .hint("Every graded frame's quality (best = 100), best first. Frames left of the dashed line are stacked.")
    }
}

/// Alignment points of the stack, drawn over the image: one shade per box size, the largest drawn
/// first and faintest, so the overlapping grids (each box half a box from the next) stay readable.
struct APOverlay: View {
    let grid: StackAPGrid
    let camera: StageCamera
    let scale: Double

    /// Stroke of the n-th size (0 = smallest): rust, pale blue, faint white dashed.
    static func style(_ n: Int) -> (color: Color, width: CGFloat, dash: [CGFloat]) {
        switch n {
        case 0: return (Theme.astroOnPlate.opacity(0.8), 1, [])
        case 1: return (Theme.skyInk.opacity(0.55), 1, [])
        default: return (Color.white.opacity(0.35), 1, [4, 3])
        }
    }

    var body: some View {
        let t = camera.xform
        let order = grid.levels.map(\.size)
        Canvas { ctx, _ in
            for (n, sz) in order.enumerated().reversed() {
                let st = Self.style(n)
                let half = Double(sz) / 2 * scale
                var path = Path()
                for (i, c) in grid.centres.enumerated() where c.count == 2 && grid.size(of: i) == sz {
                    let x = Double(c[0]) * scale, y = Double(c[1]) * scale
                    let p0 = t.toView(x - half, y - half), p1 = t.toView(x + half, y + half)
                    path.addRect(CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y))
                }
                ctx.stroke(path, with: .color(st.color), style: StrokeStyle(lineWidth: st.width, dash: st.dash))
            }
        }
    }
}

/// "34 × 48 · 14 × 72 · 3 × 144 px", each size in its overlay shade.
struct APLevelsText: View {
    let grid: StackAPGrid
    var body: some View {
        let lv = grid.levels
        HStack(spacing: 6) {
            ForEach(Array(lv.enumerated()), id: \.offset) { n, l in
                HStack(spacing: 3) {
                    RoundedRectangle(cornerRadius: 1).strokeBorder(APOverlay.style(n).color, lineWidth: 1.5)
                        .frame(width: 9, height: 9)
                    Text("\(l.count) × \(l.size)")
                }
            }
            Text("px").foregroundStyle(.secondary)
        }
        .monospacedDigit()
        .hint("Alignment points per box size. Larger boxes are matched first; the smaller ones refine them.")
    }
}

/// Keep: the rules, any percentage or any frame count, with quick values and the frames it keeps.
struct KeepControls: View {
    @Environment(StackStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Picker("Keep", selection: $store.keepMode) {
            ForEach(StackStore.KeepMode.allCases) { Text($0.title).tag($0) }
        }
        .pickerStyle(.segmented)
        .hint("Which of the best frames are stacked: by the rules (recommend_rules.yaml: 25 %, 15 % when quality falls fast, 35 % when the curve is flat), any percentage, or a fixed number of frames.")
        switch store.keepMode {
        case .rules:
            EmptyView()
        case .percent:
            LabeledContent("Best") {
                HStack(spacing: 4) {
                    TextField("Percent", value: $store.keepPct, format: .number.precision(.fractionLength(0...2)))
                        .multilineTextAlignment(.trailing).frame(width: 64).labelsHidden()
                    Text("%").foregroundStyle(.secondary)
                    Stepper("", value: $store.keepPct, in: 0.1...100, step: 1).labelsHidden()
                }
            }
            .hint("Any share of the best frames, e.g. 12.5 %. Stacks go to AS_P<percent>.")
            quick([10, 15, 25, 35, 50], unit: " %") { store.keepPct = Double($0) }
        case .frames:
            LabeledContent("Best") {
                HStack(spacing: 4) {
                    TextField("Frames", value: $store.keepFrames, format: .number.grouping(.never))
                        .multilineTextAlignment(.trailing).frame(width: 72).labelsHidden()
                    Text("frames").foregroundStyle(.secondary)
                    Stepper("", value: $store.keepFrames, in: 1...1_000_000, step: 100).labelsHidden()
                }
            }
            .hint("A fixed number of the best frames (all usable frames when a capture has fewer). Stacks go to AS_F<frames>.")
            quick([250, 500, 1000, 2000], unit: "") { store.keepFrames = $0 }
        }
        if let c = store.selected, let used = c.used {
            if let k = store.keptEstimate(used: used) {
                LabeledContent("Selected capture") {
                    Text("≈ \(k) of \(used) frames").monospacedDigit().foregroundStyle(.secondary)
                }
            } else if let kept = c.kept {
                LabeledContent("Selected capture") {
                    Text("\(kept) of \(used) frames (rules)").monospacedDigit().foregroundStyle(.secondary)
                }
            }
        }
    }

    private func quick(_ values: [Int], unit: String, set: @escaping (Int) -> Void) -> some View {
        HStack(spacing: 6) {
            ForEach(values, id: \.self) { v in
                Button("\(v)\(unit)") { set(v) }.buttonStyle(.bordered).controlSize(.small)
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
    }
}

struct StackInspector: View {
    @Environment(StackStore.self) private var store
    @AppStorage("advanced.stack") private var advanced = false

    var body: some View {
        @Bindable var store = store
        Form {
            InspectorMode(advanced: $advanced)
            if store.captures.isEmpty {
                // nothing to set before captures are found (ux-audit-2 I7)
                Section {
                    Text(store.folder == nil ? "Open a night with SER/AVI captures (⌘O)." : "No captures in this folder.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            } else {
            Section("Frames") {
                KeepControls()
                if advanced, let c = store.selected {
                    if let r = c.rejected, !r.isEmpty {
                        ForEach(r.sorted { $0.key < $1.key }, id: \.key) { k, v in
                            LabeledContent(k.capitalized(with: nil)) { Text("\(v)").monospacedDigit() }
                        }
                    }
                    if let t = c.times { Text(t).font(.caption).foregroundStyle(.secondary) }
                }
            }
            if advanced { Section("Alignment") {
                Picker("AP size", selection: $store.apSize) {
                    Text("Auto").tag(0)
                    ForEach([24, 32, 48, 64, 96], id: \.self) { Text("\($0) px").tag($0) }
                }
                .hint("Alignment point box size. Auto: about 12 % of the planet's extent. Boxes of 1.5× and 3× this size are added on top, like AS!3.")
                Picker("Drizzle", selection: $store.drizzle) {
                    Text("Off").tag(1.0); Text("1.5×").tag(1.5); Text("2×").tag(2.0)
                }
                .hint("Stack onto a finer grid; worthwhile only on undersampled captures.")
                Toggle("Sharpened twin (_conv)", isOn: $store.conv)
                    .hint("Also write the sharpened _conv stack (for the quick derotation preview).")
            } }
            if let s = store.selected?.stack {
                Section("Stack") {
                    if let r = s.raw { LabeledContent("File") { Text(URL(fileURLWithPath: r).lastPathComponent).lineLimit(1).truncationMode(.middle) } }
                    if let n = s.frames { LabeledContent("Frames") { Text("\(n)").monospacedDigit() } }
                    if let g = s.apGrid { LabeledContent("APs") { APLevelsText(grid: g) } }
                    if let t = s.seconds { LabeledContent("Time") { Text(String(format: "%.1f s", t)).monospacedDigit() } }
                    if let r = s.raw {
                        Button("Reveal in Finder", systemImage: "folder") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: r)])
                        }
                    }
                }
            }
            }
        }
        .formStyle(.grouped)
    }
}
