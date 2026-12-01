import AppKit
import Charts
import SwiftUI

// MARK: - model (mirrors derot.service.collimate_api, snake case converted)

struct CollAverage: Decodable, Hashable, Sendable {
    let offX: Double; let offY: Double; let magnitude: Double; let se: Double?
    let n: Int; let rejected: Int; let radius: Double; let obstruction: Double
}

struct CollReading: Decodable, Hashable, Sendable {
    let ok: Bool; let error: String; let warnings: [String]
    let width: Int; let height: Int
    let cx: Double; let cy: Double; let radius: Double
    let sx: Double; let sy: Double; let shadowRadius: Double; let obstruction: Double
    let offX: Double; let offY: Double; let magnitude: Double
    let holeDepth: Double; let peakLevel: Double?; let saturated: Double; let snr: Double
    let starOffset: Double; let source: String
}

struct CollTurn: Decodable, Hashable, Sendable {
    let screw: String; let turns: Double; let sixteenths: Int; let degrees: Double
    let direction: String; let label: String; let first: Bool
}

struct CollAdvice: Decodable, Hashable, Sendable { let turns: [CollTurn]; let collimated: Bool; let reason: String }
struct CollResponse: Decodable, Hashable, Sendable {
    let gain: Double; let rotationDeg: Double; let mirrored: Bool; let residual: Double; let parityRatio: Double; let steps: Int
}
struct CollSegment: Decodable, Hashable, Sendable {
    let turns: [Double]; let kind: String; let started: Double; let readings: Int; let good: Int; let average: CollAverage?
}
struct CollGuide: Decodable, Hashable, Sendable { let phase: String; let text: String; let probe: [Double]? }
struct CollPoint: Decodable, Hashable, Sendable { let t: Double; let m: Double }
struct CollOptions: Decodable, Hashable, Sendable {
    let window: Int; let minReadings: Int; let tolerance: Double; let probeSixteenths: Int
}
struct CollSim: Decodable, Hashable, Sendable { let trueOffX: Double; let trueOffY: Double }

struct CollState: Decodable, Sendable {
    let started: Double
    let segments: [CollSegment]
    let current: CollAverage?
    let last: CollReading?
    let response: CollResponse?
    let advice: CollAdvice?
    let guide: CollGuide
    let warnings: [String]
    let totalTurns: [Double]
    let history: [CollPoint]
    let options: CollOptions
    let source: String
    let folder: String?
    let running: Bool
    let seq: Int
    let frameName: String
    let files: Int
    let errors: [String]
    let log: String?
    let simulator: CollSim?
}

/// Amber = clockwise (tighten), blue = counter-clockwise: direction is colour-coded, not only glyphs.
enum TurnColor {
    static let clockwise = Color(hex: 0xF2A93B)
    static let counter = Color(hex: 0x6FB3D9)
    static func of(_ turns: Double) -> Color { turns >= 0 ? clockwise : counter }
}

func sixteenthsText(_ n: Int) -> String {
    let whole = n / 16, rest = n % 16
    guard rest > 0 else { return "\(whole)" }
    var a = rest, b = 16
    while a % 2 == 0 { a /= 2; b /= 2 }
    return whole > 0 ? "\(whole) \(a)/\(b)" : "\(a)/\(b)"
}

func directionWords(_ dx: Double, _ dy: Double) -> String {
    let ang = (atan2(-dy, dx) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360)
    let names = ["right", "up-right", "up", "up-left", "left", "down-left", "down", "down-right"]
    return names[Int((ang + 22.5) / 45) % 8]
}

@MainActor @Observable
final class CollimateStore {
    let service: DerotService
    let camera = StageCamera()
    var state: CollState?
    var image: NSImage?
    var imageSize: CGSize = .zero
    var error: String?
    var busy = false
    // manual turn entry
    var manualScrew = 0
    var manualSixteenths = 2
    var manualClockwise = true
    private var poller: Task<Void, Never>?
    private var shownSeq = -1
    private var fitted = false

    init(service: DerotService) { self.service = service }

    var isOpen: Bool { state?.running == true }
    var donutRect: CGRect? {
        guard let r = state?.last, r.ok else { return nil }
        return CGRect(x: r.cx - 1.5 * r.radius, y: r.cy - 1.5 * r.radius, width: 3 * r.radius, height: 3 * r.radius)
    }

    func openFolder(_ folder: String, includeExisting: Bool = false) async {
        await open(["source": .string("folder"), "folder": .string(folder), "include_existing": .bool(includeExisting)])
    }

    func openSimulator(seed: Int = Int.random(in: 1...9999)) async {
        await open(["source": .string("simulator"), "seed": .number(Double(seed))])
    }

    private func open(_ body: [String: JSONValue]) async {
        do {
            image = nil; shownSeq = -1; fitted = false
            state = try await service.postJSON("api/collimate/open", body)
            startPolling()
        } catch { self.error = error.localizedDescription }
    }

    func close() async {
        poller?.cancel(); poller = nil
        _ = try? await service.postData("api/collimate/close", [:])
        await refresh()
    }

    func startPolling() {
        poller?.cancel()
        poller = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .milliseconds(400))
            }
        }
    }

    func refresh() async {
        do {
            let s: CollState = try await service.getJSON("api/collimate/state")
            state = s
            if s.seq != shownSeq, s.seq > 0 {
                shownSeq = s.seq
                let data = try await service.getData("api/collimate/frame")
                if let img = NSImage(data: data) {
                    let rep = img.representations.first
                    let size = CGSize(width: rep?.pixelsWide ?? Int(img.size.width), height: rep?.pixelsHigh ?? Int(img.size.height))
                    image = img
                    if size != imageSize { imageSize = size; camera.imageSize = size; fitted = false }
                    if !fitted, let r = donutRect { camera.fit(r, margin: 0.9); fitted = true }
                }
            }
        } catch is CancellationError {
        } catch {
            if (error as? URLError)?.code != .cancelled { self.error = error.localizedDescription }
        }
    }

    func record(_ turns: [Double], kind: String) async {
        guard turns.count == 3, turns.contains(where: { $0 != 0 }) else { return }
        busy = true; defer { busy = false }
        do {
            state = try await service.postJSON("api/collimate/record",
                ["turns": .array(turns.map { .number($0) }), "kind": .string(kind)])
        } catch { self.error = error.localizedDescription }
    }

    func recordProbe() async {
        guard let p = state?.guide.probe else { return }
        await record(p, kind: "probe")
    }

    /// The person made the advised turns (rounded to what the rows show).
    func applyAdvice() async {
        guard let a = state?.advice, !a.collimated else { return }
        await record(a.turns.map(\.turns), kind: "advice")
    }

    func recordManual() async {
        var t = [0.0, 0.0, 0.0]
        t[manualScrew] = Double(manualSixteenths) / 16 * (manualClockwise ? 1 : -1)
        await record(t, kind: "manual")
    }

    func post(_ path: String, _ body: [String: JSONValue] = [:]) async {
        do { state = try await service.postJSON("api/collimate/\(path)", body) }
        catch { self.error = error.localizedDescription }
    }

    func setOption(_ key: String, _ value: Double) async { await post("options", [key: .number(value)]) }

    func analyse(_ path: String) async { await post("analyse", ["path": .string(path)]) }
}

// MARK: - view

struct CollimateView: View {
    @Environment(CollimateStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    var body: some View {
        NavigationSplitView {
            CollimateSidebar().navigationSplitViewColumnWidth(min: 240, ideal: 280)
        } detail: {
            VStack(spacing: 0) {
                ImageStage(image: store.image, pixelSize: store.imageSize, camera: store.camera, fitRect: store.donutRect) { cam in
                    if let r = store.state?.last, r.ok { DonutOverlay(r: r, camera: cam) }
                }
                .overlay {
                    if store.state == nil || (store.image == nil && !store.isOpen) {
                        ContentUnavailableView {
                            Label("Collimate", systemImage: "scope")
                        } description: {
                            Text("Watch the folder ASICap saves snapshots to (defocused star, star centred), or practise on the simulator.")
                        } actions: {
                            HStack {
                                Button("Watch folder…") { if let d = chooseFolder(prompt: "Watch") { Task { await store.openFolder(d) } } }
                                    .buttonStyle(.glassProminent)
                                Button("Simulator") { Task { await store.openSimulator() } }.buttonStyle(.glass)
                            }
                        }
                    }
                }
                .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.donutRect).padding(14) }
                .overlay(alignment: .topLeading) { OffsetHUD().padding(14) }
                .overlay(alignment: .bottom) {
                    if let g = store.state?.guide, store.isOpen {
                        Text(store.state?.advice.map { $0.collimated ? "Collimated. \($0.reason)" : $0.reason } ?? g.text)
                            .font(.callout).lineLimit(2)
                            .padding(.horizontal, 14).padding(.vertical, 8)
                            .glassEffect(.regular, in: .capsule).padding(.bottom, 18)
                    }
                }
                .overlay(alignment: .top) {
                    VStack(spacing: 6) {
                        if let e = store.error { ErrorBanner(text: e) { store.error = nil } }
                        ForEach(store.state?.warnings ?? [], id: \.self) { w in
                            Label(w, systemImage: "exclamationmark.triangle").font(.callout).lineLimit(2)
                                .padding(.horizontal, 12).padding(.vertical, 6)
                                .glassEffect(.regular.tint(Theme.run.opacity(0.3)), in: .capsule)
                        }
                        if let r = store.state?.last, !r.ok {
                            Label(r.error, systemImage: "eye.slash").font(.callout)
                                .padding(.horizontal, 12).padding(.vertical, 6)
                                .glassEffect(.regular.tint(Theme.run.opacity(0.3)), in: .capsule)
                        }
                    }
                    .padding(.top, 12).padding(.horizontal, 80)
                }
                if let s = store.state, s.history.count > 1 {
                    ConvergenceChart(points: s.history, tolerance: s.options.tolerance, marks: s.segments.dropFirst().map(\.started))
                        .frame(height: 140).padding(.horizontal, 16).padding(.vertical, 10)
                }
            }
            .inspector(isPresented: $showInspector) {
                CollimateInspector().inspectorColumnWidth(min: 300, ideal: 340, max: 440)
            }
        }
        .navigationTitle("Collimate")
        .navigationSubtitle(subtitle)
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { if let d = chooseFolder(prompt: "Watch") { Task { await store.openFolder(d) } } } label: {
                    Label("Watch folder", systemImage: "folder.badge.gearshape")
                }
                .help("Watch the folder your capture software saves snapshots to (ASICap, FireCapture)")
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Button { if let f = chooseFile(types: ["png", "tif", "tiff", "fits", "fit", "jpg", "ser", "avi"]) { Task { await store.analyse(f) } } } label: {
                    Label("Add frame", systemImage: "photo.badge.plus")
                }
                .help("Measure one saved frame or a short SER/AVI capture now")
                .disabled(store.state?.source.isEmpty ?? true)
                Button { Task { await store.openSimulator() } } label: { Label("Simulator", systemImage: "cube.transparent") }
                    .help("Practise on a simulated telescope with a hidden, random rig")
                Toggle(isOn: Binding(get: { app.nightVision }, set: { app.nightVision = $0 })) {
                    Label("Night vision", systemImage: "moon.stars")
                }
                .help("Red-on-black display that keeps your dark adaptation")
                Button { Task { await store.close() } } label: { Label("Stop", systemImage: "stop.circle") }
                    .help("Stop watching (the session log stays in <folder>/collimation)")
                    .disabled(!store.isOpen)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Advice", systemImage: "sidebar.trailing") }
            }
        }
    }

    private var subtitle: String {
        guard let s = store.state, !s.source.isEmpty else { return "" }
        if s.source == "simulator" { return "Simulator" }
        return s.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""
    }
}

/// Offset, its direction and the noise, over the stage.
struct OffsetHUD: View {
    @Environment(CollimateStore.self) private var store

    var body: some View {
        if let c = store.state?.current {
            VStack(alignment: .leading, spacing: 2) {
                Text(String(format: "%.1f %%", c.magnitude * 100))
                    .font(Theme.brand(26, .semibold).monospacedDigit())
                HStack(spacing: 6) {
                    Text(directionWords(c.offX, c.offY))
                    if let se = c.se, se.isFinite { Text(String(format: "± %.1f %%", se * 100)).monospacedDigit() }
                    Text("· \(c.n) frames").foregroundStyle(.secondary)
                }
                .font(.caption)
            }
            .padding(.horizontal, 14).padding(.vertical, 8)
            .glassEffect(.regular, in: .rect(cornerRadius: 14))
            .help("Secondary shadow offset from the disc centre, as a fraction of the disc radius (average of the newest frames, ± standard error)")
        }
    }
}

/// Fitted outer disc and shadow, and the offset arrow (5x).
struct DonutOverlay: View {
    let r: CollReading
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        Canvas { ctx, _ in
            func circle(_ x: Double, _ y: Double, _ rad: Double) -> Path {
                let p0 = t.toView(x - rad, y - rad), p1 = t.toView(x + rad, y + rad)
                return Path(ellipseIn: CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y))
            }
            ctx.stroke(circle(r.cx, r.cy, r.radius), with: .color(Theme.astroOnPlate.opacity(0.8)), lineWidth: 1.2)
            ctx.stroke(circle(r.sx, r.sy, r.shadowRadius), with: .color(TurnColor.counter.opacity(0.9)), lineWidth: 1.2)
            let c = t.toView(r.cx, r.cy)
            var cross = Path()
            cross.move(to: CGPoint(x: c.x - 6, y: c.y)); cross.addLine(to: CGPoint(x: c.x + 6, y: c.y))
            cross.move(to: CGPoint(x: c.x, y: c.y - 6)); cross.addLine(to: CGPoint(x: c.x, y: c.y + 6))
            ctx.stroke(cross, with: .color(Theme.astroOnPlate), lineWidth: 1)
            let k = min(5.0, 0.9 / max(r.magnitude, 1e-6))
            let tip = t.toView(r.cx + r.offX * r.radius * k, r.cy + r.offY * r.radius * k)
            var arrow = Path()
            arrow.move(to: c); arrow.addLine(to: tip)
            let ang = atan2(tip.y - c.y, tip.x - c.x)
            for s in [-1.0, 1.0] {
                arrow.move(to: tip)
                arrow.addLine(to: CGPoint(x: tip.x - 10 * cos(ang + s * 0.45), y: tip.y - 10 * sin(ang + s * 0.45)))
            }
            ctx.stroke(arrow, with: .color(Theme.runOnPlate), style: StrokeStyle(lineWidth: 2, lineCap: .round))
        }
    }
}

struct ConvergenceChart: View {
    let points: [CollPoint]
    let tolerance: Double
    let marks: [Double]

    var body: some View {
        let t0 = points.first?.t ?? 0
        VStack(alignment: .leading, spacing: 4) {
            Text("Offset over time").font(.caption.weight(.semibold))
            Chart {
                ForEach(Array(points.enumerated()), id: \.offset) { _, p in
                    PointMark(x: .value("s", p.t - t0), y: .value("Offset %", p.m * 100))
                        .symbolSize(10).foregroundStyle(Theme.astro.opacity(0.7))
                }
                ForEach(marks.filter { $0 >= t0 }, id: \.self) { m in
                    RuleMark(x: .value("turn", m - t0)).foregroundStyle(Theme.run.opacity(0.6))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
                RuleMark(y: .value("tolerance", tolerance * 100)).foregroundStyle(Theme.astro)
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [5, 3]))
            }
            .chartXAxisLabel("seconds")
            .chartYAxisLabel("offset %")
        }
        .help("Every frame's offset; dashed orange lines = recorded turns, teal line = tolerance")
    }
}

struct CollimateSidebar: View {
    @Environment(CollimateStore.self) private var store

    var body: some View {
        List {
            if let s = store.state, !s.source.isEmpty {
                Section("Source") {
                    Label(s.source == "simulator" ? "Simulator (hidden rig)" : (s.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""),
                          systemImage: s.source == "simulator" ? "cube.transparent" : "folder")
                    LabeledContent("Frames") { Text("\(s.seq)").monospacedDigit() }
                    if s.source == "folder" { LabeledContent("Files") { Text("\(s.files)").monospacedDigit() } }
                    if !s.frameName.isEmpty { Text(s.frameName).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle) }
                    if !s.running { Text("Stopped").font(.caption).foregroundStyle(.secondary) }
                    ForEach(s.errors, id: \.self) { Text($0).font(.caption).foregroundStyle(Theme.run) }
                }
                Section("Steps") {
                    ForEach(Array(s.segments.enumerated().reversed()), id: \.offset) { i, seg in
                        StepRow(index: i, seg: seg)
                    }
                }
            }
        }
    }
}

struct StepRow: View {
    let index: Int
    let seg: CollSegment

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(index == 0 ? "Start" : seg.kind.capitalized).font(.callout.weight(.medium))
                Spacer()
                if let a = seg.average {
                    Text(String(format: "%.1f %%", a.magnitude * 100)).monospacedDigit().font(.callout)
                }
            }
            HStack(spacing: 8) {
                ForEach(0..<3, id: \.self) { i in
                    let t = i < seg.turns.count ? seg.turns[i] : 0
                    if t != 0 {
                        Text("\(["A", "B", "C"][i]) \(t > 0 ? "↻" : "↺") \(turnText(t))")
                            .foregroundStyle(TurnColor.of(t)).font(.caption.monospacedDigit())
                    }
                }
                Spacer()
                Text("\(seg.good) frames").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }
}

func turnText(_ t: Double) -> String {
    let n = Int((abs(t) * 16).rounded())
    return n > 0 && abs(abs(t) * 16 - Double(n)) < 0.05 ? sixteenthsText(n) : String(format: "%.0f°", abs(t) * 360)
}

struct CollimateInspector: View {
    @Environment(CollimateStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Form {
            if let s = store.state, !s.source.isEmpty {
                Section("Advice") {
                    CellDiagram(advice: s.advice).frame(height: 190).frame(maxWidth: .infinity)
                    if let a = s.advice {
                        ForEach(a.turns, id: \.screw) { ScrewRow(t: $0, collimated: a.collimated) }
                        Text(a.reason).font(.caption).foregroundStyle(.secondary)
                        Button { Task { await store.applyAdvice() } } label: {
                            Label("I made these turns", systemImage: "checkmark.circle")
                        }
                        .buttonStyle(.glassProminent).tint(Theme.astro)
                        .disabled(a.collimated || store.busy)
                        .help("Record the advised turns as made. Turn each screw as shown first; in push–pull pairs, back off the opposing screw before tightening.")
                    } else {
                        Text(s.guide.text).font(.callout)
                        if let p = s.guide.probe, let i = p.firstIndex(where: { $0 != 0 }) {
                            Button { Task { await store.recordProbe() } } label: {
                                Label("I turned \(["A", "B", "C"][i]) \(sixteenthsText(Int((abs(p[i]) * 16).rounded()))) ↻", systemImage: "hand.point.up.left")
                            }
                            .buttonStyle(.glassProminent).tint(TurnColor.clockwise)
                            .disabled(store.busy)
                            .help("Turn the screw clockwise (seen from behind) first, then record it. Two probes (A, then B) teach the app your telescope: no camera angle or mirror count needed.")
                        }
                    }
                }
                if let r = s.response {
                    Section("Calibration") {
                        LabeledContent("Response") { Text(String(format: "%.0f %% per turn", r.gain * 100)).monospacedDigit() }
                        LabeledContent("Rotation") { Text(String(format: "%.0f°", r.rotationDeg)).monospacedDigit() }
                        LabeledContent("Mirrored") { Text(r.mirrored ? "yes" : "no") }
                        LabeledContent("Fit") { Text(String(format: "%.0f %% misfit · %d steps", r.residual * 100, r.steps)).monospacedDigit() }
                    }
                    .help("Learned from your recorded turns: how far one turn moves the shadow, and in which direction on the sensor. Every correction refines it.")
                }
                Section("Record a turn") {
                    Picker("Screw", selection: $store.manualScrew) {
                        Text("A").tag(0); Text("B").tag(1); Text("C").tag(2)
                    }
                    .pickerStyle(.segmented)
                    Picker("Amount", selection: $store.manualSixteenths) {
                        ForEach([1, 2, 4, 8, 16], id: \.self) { Text(sixteenthsText($0) + " turn").tag($0) }
                    }
                    Picker("Direction", selection: $store.manualClockwise) {
                        Text("↻ clockwise").tag(true); Text("↺ counter").tag(false)
                    }
                    .pickerStyle(.segmented)
                    HStack {
                        Button("Record") { Task { await store.recordManual() } }.disabled(store.busy)
                        Spacer()
                        Button("Undo last") { Task { await store.post("undo") } }.disabled(s.segments.count < 2)
                        Button("Start over") { Task { await store.post("reset") } }
                    }
                }
                .help("Any turn you made that the app did not suggest. + = clockwise seen from behind the telescope.")
                Section("Settings") {
                    Picker("Average", selection: Binding(get: { s.options.window }, set: { v in Task { await store.setOption("window", Double(v)) } })) {
                        ForEach([3, 5, 10, 20, 40], id: \.self) { Text("\($0) frames").tag($0) }
                    }
                    .help("Frames averaged per step: more frames beat the seeing down")
                    Picker("Tolerance", selection: Binding(get: { s.options.tolerance }, set: { v in Task { await store.setOption("tolerance", v) } })) {
                        ForEach([0.01, 0.02, 0.03, 0.05], id: \.self) { Text(String(format: "%.0f %%", $0 * 100)).tag($0) }
                    }
                    .help("Offset (fraction of the donut radius) counted as collimated")
                    Picker("Probe", selection: Binding(get: { s.options.probeSixteenths }, set: { v in Task { await store.setOption("probe_sixteenths", Double(v)) } })) {
                        ForEach([1, 2, 4], id: \.self) { Text(sixteenthsText($0) + " turn").tag($0) }
                    }
                    .help("Size of the calibration turns")
                    if let log = s.log {
                        Button("Reveal session log", systemImage: "doc.text") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: log)])
                        }
                    }
                }
            } else {
                Section("How it works") {
                    Text("1. Defocus a bright star until the secondary's shadow shows clearly; centre it.\n2. Save snapshots from ASICap into the watched folder (or capture short AVIs).\n3. Record two probe turns (A, then B): the app learns your telescope.\n4. Make the advised turns; repeat until collimated.")
                        .font(.callout)
                }
            }
        }
        .formStyle(.grouped)
    }
}

struct ScrewRow: View {
    let t: CollTurn
    let collimated: Bool

    var body: some View {
        HStack {
            Text(t.screw).font(Theme.brand(15, .semibold).monospaced()).frame(width: 22)
            Text(t.direction == "leave" ? "leave it" : t.label)
                .font(.callout.monospacedDigit())
                .foregroundStyle(t.direction == "leave" || collimated ? .secondary : TurnColor.of(t.turns))
            Spacer()
            if t.first && !collimated {
                Text("start here").font(.caption.weight(.semibold))
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(TurnColor.of(t.turns).opacity(0.2), in: .capsule)
            }
        }
    }
}

/// The primary cell seen from behind: screws A (top), B (lower left), C (lower right) with the
/// advised turn of each (amber = clockwise, blue = counter-clockwise).
struct CellDiagram: View {
    let advice: CollAdvice?

    var body: some View {
        Canvas { ctx, size in
            let c = CGPoint(x: size.width / 2, y: size.height / 2)
            let rad = min(size.width, size.height) / 2 - 22
            ctx.stroke(Path(ellipseIn: CGRect(x: c.x - rad, y: c.y - rad, width: 2 * rad, height: 2 * rad)),
                       with: .color(.secondary.opacity(0.6)), lineWidth: 1.5)
            ctx.stroke(Path(ellipseIn: CGRect(x: c.x - rad * 0.33, y: c.y - rad * 0.33, width: rad * 0.66, height: rad * 0.66)),
                       with: .color(.secondary.opacity(0.3)), lineWidth: 1)
            for (i, az) in [90.0, 210.0, 330.0].enumerated() {
                let a = az * .pi / 180
                let p = CGPoint(x: c.x + rad * 0.78 * cos(a), y: c.y - rad * 0.78 * sin(a))
                let turn = advice?.turns[safe: i]
                let active = turn.map { $0.direction != "leave" && !(advice?.collimated ?? true) } ?? false
                let col = active ? TurnColor.of(turn!.turns) : Color.secondary
                ctx.fill(Path(ellipseIn: CGRect(x: p.x - 9, y: p.y - 9, width: 18, height: 18)), with: .color(col.opacity(active ? 0.9 : 0.35)))
                ctx.draw(Text(["A", "B", "C"][i]).font(.system(size: 11, weight: .bold, design: .monospaced)).foregroundStyle(.black), at: p)
                if active, let t = turn {
                    // an arc around the screw showing the turn direction and size (up to one turn)
                    let sweep = min(abs(t.turns), 1) * 2 * .pi
                    var arc = Path()
                    arc.addArc(center: p, radius: 15, startAngle: .radians(-.pi / 2),
                               endAngle: .radians(-.pi / 2 + (t.turns > 0 ? sweep : -sweep)), clockwise: t.turns < 0)
                    ctx.stroke(arc, with: .color(col), style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    let lbl = CGPoint(x: c.x + rad * 1.0 * cos(a), y: c.y - rad * 1.0 * sin(a) + (az == 90 ? -6 : 10))
                    ctx.draw(Text(t.label).font(.system(size: 10).monospacedDigit()).foregroundStyle(col), at: lbl)
                }
            }
            ctx.draw(Text("seen from behind").font(.caption2).foregroundStyle(.secondary), at: CGPoint(x: c.x, y: size.height - 6))
        }
        .help("The mirror cell seen from behind the telescope. Mark your screws A (top), B, C going counter-clockwise; any labelling works if you keep it.")
    }
}

extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}
