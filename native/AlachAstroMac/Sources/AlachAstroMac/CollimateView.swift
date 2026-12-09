import AppKit
import Charts
import ScreenCaptureKit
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
    /// Part of the frame searched for the star [x, y, w, h] (a captured window's preview); empty = all.
    let area: [Int]?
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

/// What is adjusted and how (core/collimate/profiles.py).
struct CollElement: Decodable, Hashable, Sendable {
    let key: String; let title: String; let view: String; let diagram: String; let hardware: String
    let eachTurn: String; let probeSixteenths: Int; let maxSixteenths: Int?; let pushPull: Bool; let locks: Bool
    let note: String; let seenFrom: String
}
struct CollProfile: Decodable, Hashable, Sendable {
    let kind: String; let title: String; let supported: Bool; let elements: [CollElement]; let before: [String]
    let obstruction: Double?; let reason: String
}
/// The active setup's telescope, from `/api/collimate/profile`: ready, or why collimation cannot start.
struct CollTelescope: Decodable, Hashable, Sendable {
    let ready: Bool; let message: String; let setup: String?; let scope: String?; let kind: String?
    let profile: CollProfile?; let obstruction: Double?
}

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
    let profile: CollProfile?
    let element: String?
    let equipment: CollTelescope?

    var adjusted: CollElement? { profile?.elements.first { $0.key == element } ?? profile?.elements.first }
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
    /// One-line note (e.g. the setup changed and the session restarted for the new telescope).
    var notice: String?
    var busy = false
    // manual turn entry
    var manualScrew = 0
    var manualSixteenths = 2
    var manualClockwise = true
    // live capture of another app's window (7b)
    var windows: [CaptureWindow] = []
    var showWindowPicker = false
    var needsPermission = false
    var liveWindow: CaptureWindow?
    var regionMode = false
    var followStar = true
    /// Normalised (0...1) rectangle of the window that is measured; nil = whole window.
    var region: CGRect? { didSet { streamer?.region = region } }
    private var streamer: WindowStreamer?
    /// The Capture tab's camera (Phase 8a): frames straight from the camera, no window capture.
    @ObservationIgnored weak var capture: CaptureStore?
    var usingCamera = false
    private var scWindows: [CGWindowID: SCWindow] = [:]
    private var poller: Task<Void, Never>?
    /// Bumped when a session opens or closes: a state request still in flight from before is dropped
    /// (a poll answered after close() put the old running state back).
    private var sessionGen = 0
    private var shownSeq = -1
    private var fitted = false

    /// The active setup's telescope; collimation starts only when it is `ready`.
    var telescope: CollTelescope?
    /// The telescope the running session was set up for. setupChanged compares against this, not
    /// the telescope loaded just before: saving equipment makes the view call setupChanged too, and
    /// a concurrent call that loaded the new telescope first made the other one see "no change".
    private var sessionTelescope: CollTelescope?

    init(service: DerotService) { self.service = service }

    func loadTelescope() async {
        telescope = try? await service.getJSON("api/collimate/profile")
    }

    /// The active setup (or its telescope type) changed: a running session starts again for the new
    /// telescope on the same source (the learned response belongs to the old screws); a setup that
    /// cannot be collimated stops it, and the stage says why.
    /// Calls run one after another (the view and a self-test may call at once): each caller waits for
    /// any change already in flight, so it returns only once the session follows the new setup.
    /// The equipment revision last applied: the tab shown again with the same equipment reads nothing.
    @ObservationIgnored private var seenRevision: Int?

    func setupChanged(revision: Int) async {
        guard revision != seenRevision else { return }
        seenRevision = revision
        await setupChanged()
    }

    func setupChanged() async {
        let previous = setupTask
        let task = Task { @MainActor [weak self] in
            await previous?.value
            await self?.applySetupChange()
        }
        setupTask = task
        await task.value
    }

    private var setupTask: Task<Void, Never>?

    private func applySetupChange() async {
        await loadTelescope()
        guard isOpen else { return }
        guard telescope?.ready == true else {
            sessionTelescope = telescope
            await close()
            return
        }
        let before = sessionTelescope
        guard before?.setup != telescope?.setup || before?.kind != telescope?.kind
                || before?.obstruction != telescope?.obstruction else { return }
        sessionTelescope = telescope
        do {
            state = try await service.postJSON("api/collimate/telescope", [:])
            notice = "Setup changed to \(telescope?.setup ?? "?") (\(telescope?.profile?.title ?? "")): calibration starts again."
        } catch { self.error = error.localizedDescription }
    }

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

    /// Practice through the live path: the hidden rig is shown in a window of this app that looks
    /// like a capture program, and that window is captured like ASICap's.
    func openSimulatorWindow(seed: Int = Int.random(in: 1...9999)) async {
        showWindowPicker = false
        SimulatorWindow.show(service: service)
        try? await Task.sleep(for: .milliseconds(600))   // on screen before it can be listed
        do {
            let (list, byID) = try await capturableWindows()
            windows = list; scWindows = byID; needsPermission = false
        } catch {
            windows = []; needsPermission = true; showWindowPicker = true
            SimulatorWindow.close()
            return
        }
        guard let w = windows.first(where: \.isSimulator) else {
            error = "The simulator window did not appear."; SimulatorWindow.close(); return
        }
        await startLive(w, simulate: seed)
    }

    private func open(_ body: [String: JSONValue]) async {
        if body["source"]?.string != "stream" { await stopLive() }
        await loadTelescope()
        guard telescope?.ready == true else { return }   // the stage shows what to set up
        do {
            image = nil; shownSeq = -1; fitted = false
            sessionGen += 1
            sessionTelescope = telescope
            state = try await service.postJSON("api/collimate/open", body)
            startPolling()
        } catch { self.error = error.localizedDescription }
    }

    func close() async {
        await stopLive()
        SimulatorWindow.close()
        poller?.cancel(); poller = nil
        sessionGen += 1
        _ = try? await service.postData("api/collimate/close", [:])
        image = nil; shownSeq = -1; fitted = false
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
            let gen = sessionGen
            let s: CollState = try await service.getJSON("api/collimate/state")
            guard gen == sessionGen else { return }   // answered for a session opened or closed since
            state = s
            if let r = s.last { follow(r) }
            if s.running, s.seq != shownSeq, s.seq > 0 {   // a stopped session shows the start screen
                shownSeq = s.seq
                let data = try await service.getData("api/collimate/frame")
                guard gen == sessionGen else { return }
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

    // MARK: live window (7b)

    var isLive: Bool { streamer != nil || usingCamera }

    /// Collimate from the camera itself: raw frames a few times a second, measured as data
    /// (no preview crop or display stretch), while the Capture tab can keep showing the preview.
    func startCamera(id: String? = nil) async {
        await loadTelescope()
        guard telescope?.ready == true else { return }
        guard let capture else { return }
        SimulatorWindow.close()
        await open(["source": .string("stream")])
        guard state?.source == "stream" else { return }
        await capture.acquire("collimate", camera: id)
        guard capture.isRunning else {
            error = capture.error ?? "The camera did not open"
            await close(); return
        }
        usingCamera = true
        let service = self.service, gate = PushGate(), name = capture.info?.name ?? "camera"
        capture.setTap("collimate", 0.2) { frame in
            guard gate.enter() else { return }
            let g = greyFrame(frame)
            Task {
                _ = try? await service.postData("api/collimate/push", [
                    "width": .number(Double(g.width)), "height": .number(Double(g.height)),
                    "data": .string(g.data.base64EncodedString()), "name": .string(name), "camera": .bool(true)])
                gate.leave()
            }
        }
    }

    /// List windows to capture; asks for Screen Recording the first time.
    func chooseWindow() async {
        await loadTelescope()
        guard telescope?.ready == true else { return }
        if !ScreenAccess.granted { ScreenAccess.request() }
        do {
            let (list, byID) = try await capturableWindows()
            windows = list; scWindows = byID
            needsPermission = false
        } catch {
            windows = []; needsPermission = true
        }
        showWindowPicker = true
    }

    func startLive(_ w: CaptureWindow, logFolder: String? = nil, simulate: Int? = nil) async {
        guard let sc = scWindows[w.id] else { error = "That window is gone: list the windows again."; return }
        if !w.isSimulator { SimulatorWindow.close() }
        var body: [String: JSONValue] = ["source": .string("stream")]
        if let f = logFolder { body["folder"] = .string(f) }
        if let seed = simulate { body["simulate"] = .number(Double(seed)) }
        await open(body)
        guard state?.source == "stream" else { return }
        let s = makeStreamer(name: w.app)
        s.region = region
        do {
            try await s.start(window: sc)
            streamer = s; liveWindow = w
        } catch {
            self.error = "Cannot capture \(w.label): \(error.localizedDescription)"
            await close()
        }
    }

    /// Opens a stream session fed by `push(_:)` only (self-test, stills).
    func openStream() async { await open(["source": .string("stream")]) }

    func push(_ f: GreyFrame, name: String = "live") async {
        _ = try? await service.postData("api/collimate/push", [
            "width": .number(Double(f.width)), "height": .number(Double(f.height)),
            "data": .string(f.data.base64EncodedString()), "name": .string(name)])
    }

    private func makeStreamer(name: String) -> WindowStreamer {
        let service = self.service
        return WindowStreamer(send: { f in
            _ = try? await service.postData("api/collimate/push", [
                "width": .number(Double(f.width)), "height": .number(Double(f.height)),
                "data": .string(f.data.base64EncodedString()), "name": .string(name)])
        }, failed: { [weak self] msg in
            Task { @MainActor in self?.error = msg; await self?.stopLive() }
        })
    }

    func stopLive() async {
        if usingCamera {
            usingCamera = false
            capture?.setTap("collimate", 0, nil)
            await capture?.release("collimate")
        }
        guard let s = streamer else { return }
        streamer = nil; liveWindow = nil; regionMode = false
        await s.stop()
    }

    /// A rectangle dragged on the stage (image px of the frame shown) becomes the measured region.
    func setRegion(from a: CGPoint, to b: CGPoint) {
        guard imageSize.width > 0 else { return }
        let cur = region ?? CGRect(x: 0, y: 0, width: 1, height: 1)
        let r = CGRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(a.x - b.x), height: abs(a.y - b.y))
        guard r.width > 12, r.height > 12 else { return }
        region = CGRect(x: cur.minX + r.minX / imageSize.width * cur.width,
                        y: cur.minY + r.minY / imageSize.height * cur.height,
                        width: r.width / imageSize.width * cur.width,
                        height: r.height / imageSize.height * cur.height)
        regionMode = false
    }

    /// Keep the region centred on the star as it drifts with each turn.
    private func follow(_ r: CollReading) {
        guard followStar, isLive, let reg = region, r.ok, r.width > 0 else { return }
        let fx = r.cx / Double(r.width), fy = r.cy / Double(r.height)
        guard abs(fx - 0.5) > 0.12 || abs(fy - 0.5) > 0.12 else { return }
        var n = reg.offsetBy(dx: (fx - 0.5) * reg.width, dy: (fy - 0.5) * reg.height)
        n.origin.x = min(max(n.minX, 0), 1 - n.width)
        n.origin.y = min(max(n.minY, 0), 1 - n.height)
        region = n
    }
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
                    if let r = store.state?.last, !store.regionMode {
                        if let a = r.area, a.count == 4 { AreaOverlay(area: a, camera: cam) }
                        if r.ok { DonutOverlay(r: r, camera: cam) }
                    }
                }
                .overlay { if store.regionMode { RegionDragLayer() } }
                .overlay {
                    if let t = store.telescope, !t.ready, !store.isOpen {
                        ContentUnavailableView {
                            Label(t.setup == nil ? "Set up your telescope" : "\(t.profile?.title ?? "This telescope") is not supported",
                                  systemImage: t.setup == nil ? "scope" : "nosign")
                        } description: {
                            Text(t.message)
                        } actions: {
                            Button(t.setup == nil ? "Open Equipment settings" : "Change the telescope") {
                                app.openSettings("scopes")
                            }
                            .buttonStyle(.glassProminent)
                        }
                    } else if !store.isOpen {
                        ContentUnavailableView {
                            Label("Collimate", systemImage: "scope")
                        } description: {
                            Text((store.telescope?.setup.map { "\($0): \(store.telescope?.profile?.title ?? ""), adjusting the \(store.telescope?.profile?.elements.first?.title.lowercased() ?? "mirror"). " } ?? "")
                                 + "Read the camera directly, read ASICap's preview window live, watch the folder it saves snapshots to, or practise on the simulator. Defocus a bright star and centre it.")
                        } actions: {
                            HStack {
                                Button("Camera") { Task { await store.startCamera() } }
                                    .buttonStyle(.glassProminent)
                                    .help("Read the camera directly (close ASICap first)")
                                Button("Live window…") { Task { await store.chooseWindow() } }
                                    .buttonStyle(.glass)
                                Button("Watch folder…") { if let d = chooseFolder(prompt: "Watch") { Task { await store.openFolder(d) } } }
                                    .buttonStyle(.glass)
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
                        if let n = store.notice {
                            Label(n, systemImage: "scope").font(.callout).lineLimit(2)
                                .padding(.horizontal, 12).padding(.vertical, 6)
                                .glassEffect(.regular.tint(Theme.astro.opacity(0.25)), in: .capsule)
                                .onTapGesture { store.notice = nil }
                                .task(id: n) { try? await Task.sleep(for: .seconds(8)); if store.notice == n { store.notice = nil } }
                        }
                        if let r = store.state?.last, !r.ok, store.isOpen {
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
        .sheet(isPresented: Binding(get: { store.showWindowPicker }, set: { store.showWindowPicker = $0 })) {
            WindowPickerSheet().environment(store)
        }
        .navigationTitle("Collimate")
        .navigationSubtitle(subtitle)
        .task(id: app.equipment.revision) {
            await store.setupChanged(revision: app.equipment.revision)
        }
        .toolbar {
            ToolbarItemGroup(placement: .navigation) {
                Button { Task { await store.startCamera() } } label: {
                    Label("Camera", systemImage: "camera.aperture")
                }
                .help("Read the camera directly (the Capture tab's camera; close ASICap first)")
                Button { Task { await store.chooseWindow() } } label: {
                    Label("Live window", systemImage: "macwindow.badge.plus")
                }
                .help("Read the capture program's preview window live (ASICap keeps the camera)")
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
        if s.source == "stream" {
            if store.usingCamera { return "Camera · \(store.capture?.info?.name ?? "")" }
            return store.liveWindow.map { "Live · \($0.app)" } ?? "Live"
        }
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

/// The part of a captured window searched for the star (its preview), dashed.
struct AreaOverlay: View {
    let area: [Int]
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        Canvas { ctx, _ in
            let p0 = t.toView(Double(area[0]) - 0.5, Double(area[1]) - 0.5)
            let p1 = t.toView(Double(area[0] + area[2]) - 0.5, Double(area[1] + area[3]) - 0.5)
            ctx.stroke(Path(CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y)),
                       with: .color(Theme.astroOnPlate.opacity(0.55)), style: StrokeStyle(lineWidth: 1, dash: [6, 5]))
        }
        .allowsHitTesting(false)
        .help("Searched for the star: the capture program's preview (its panels are left out)")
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
                    Label(s.source == "simulator" ? "Simulator (hidden rig)"
                          : s.source == "stream" ? (store.usingCamera ? (store.capture?.info?.name ?? "Camera") : (store.liveWindow?.label ?? "Live window"))
                          : (s.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""),
                          systemImage: s.source == "simulator" ? "cube.transparent" : s.source == "stream" ? "macwindow" : "folder")
                        .lineLimit(2)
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
                if s.source == "stream", store.usingCamera {
                    Section("Camera") {
                        Text(store.capture?.info?.name ?? "Camera").font(.callout)
                        Text("Frames come straight from the camera (raw levels, no window capture). Set exposure and gain in the Capture tab: keep the donut's brightest part below 80 %.")
                            .font(.caption).foregroundStyle(.secondary)
                        Button("Stop the camera", systemImage: "stop.circle") { Task { await store.close() } }
                    }
                } else if s.source == "stream" {
                    Section("Live window") {
                        if let w = store.liveWindow {
                            Text(w.label).font(.callout).lineLimit(2)
                        }
                        HStack {
                            Button(store.regionMode ? "Drag on the image…" : "Select region") {
                                if store.regionMode { store.regionMode = false } else { store.regionMode = true }
                            }
                            .help("Drag a rectangle around the star on the image: only that part of the window is measured (keeps the capture program's buttons and text out)")
                            Button("Whole window") { store.region = nil; store.regionMode = false }
                                .disabled(store.region == nil)
                        }
                        Toggle("Follow the star", isOn: $store.followStar)
                            .help("Move the region with the star as it drifts after each turn")
                        Text("Set the capture program's preview to a fixed zoom with no auto-stretch; keep exposure and gain on manual.")
                            .font(.caption).foregroundStyle(.secondary)
                        Button("Stop live capture", systemImage: "stop.circle") { Task { await store.close() } }
                            .disabled(!store.isLive)
                    }
                }
                if let p = s.profile, let el = s.adjusted {
                    Section("Telescope") {
                        LabeledContent(s.equipment?.setup ?? "Setup") { Text(p.title) }
                        if p.elements.count > 1 {
                            Picker("Adjust", selection: Binding(get: { el.key }, set: { k in Task { await store.post("element", ["element": .string(k)]) } })) {
                                ForEach(p.elements, id: \.key) { Text($0.title).tag($0.key) }
                            }
                            .help("Which mirror you collimate now (starts the calibration over)")
                        } else {
                            LabeledContent("Adjust") { Text(el.title) }
                        }
                        Text(el.hardware + ". " + el.eachTurn).font(.caption).foregroundStyle(.secondary)
                        DisclosureGroup("Before you start") {
                            ForEach(Array(p.before.enumerated()), id: \.offset) { i, b in
                                Text("\(i + 1). \(b)").font(.caption).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                }
                Section("Advice") {
                    CellDiagram(advice: s.advice, element: s.adjusted).frame(height: 190).frame(maxWidth: .infinity)
                    if let el = s.adjusted, !el.note.isEmpty { Text(el.note).font(.caption).foregroundStyle(.secondary) }
                    if let a = s.advice {
                        ForEach(a.turns, id: \.screw) { ScrewRow(t: $0, collimated: a.collimated) }
                        Text(a.reason).font(.caption).foregroundStyle(.secondary)
                        Button { Task { await store.applyAdvice() } } label: {
                            Label("I made these turns", systemImage: "checkmark.circle")
                        }
                        .buttonStyle(.glassProminent).tint(Theme.astro)
                        .disabled(a.collimated || store.busy)
                        .help("Record the advised turns as made (directions \(s.adjusted?.seenFrom ?? "seen from behind the telescope")). \(s.adjusted?.eachTurn ?? "")")
                    } else {
                        Text(s.guide.text).font(.callout)
                        if let p = s.guide.probe, let i = p.firstIndex(where: { $0 != 0 }) {
                            Button { Task { await store.recordProbe() } } label: {
                                Label("I turned \(["A", "B", "C"][i]) \(sixteenthsText(Int((abs(p[i]) * 16).rounded()))) ↻", systemImage: "hand.point.up.left")
                            }
                            .buttonStyle(.glassProminent).tint(TurnColor.clockwise)
                            .disabled(store.busy)
                            .help("Turn the screw clockwise (\(s.adjusted?.seenFrom ?? "seen from behind the telescope")) first, then record it. Two probes (A, then B) teach the app your telescope: no camera angle or mirror count needed.")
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
                .help("Any turn you made that the app did not suggest. Clockwise = \(s.adjusted?.seenFrom ?? "seen from behind the telescope").")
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
                if let t = store.telescope, let p = t.profile, t.ready {
                    Section("Telescope") {
                        LabeledContent(t.setup ?? "Setup") { Text(p.title) }
                        LabeledContent("Adjust") { Text(p.elements.map(\.title).joined(separator: " or ")) }
                        ForEach(Array(p.before.enumerated()), id: \.offset) { i, b in
                            Text("\(i + 1). \(b)").font(.caption).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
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
    var element: CollElement? = nil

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
            ctx.draw(Text(element?.diagram ?? "Primary cell seen from behind").font(.caption2).foregroundStyle(.secondary),
                     at: CGPoint(x: c.x, y: size.height - 6))
        }
        .help("\(element?.diagram ?? "The mirror cell seen from behind the telescope"). Mark your screws A (top), B, C going counter-clockwise as you see them; any labelling works if you keep it.")
    }
}

extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}

/// Pick the capture program's window (Screen Recording permission is needed once).
struct WindowPickerSheet: View {
    @Environment(CollimateStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var pick: CGWindowID?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Live window").font(Theme.brand(18, .semibold))
            if store.needsPermission {
                Label("AlachAstroSoft needs Screen Recording permission to read another app's window.", systemImage: "lock.shield")
                Text("Allow it in System Settings → Privacy & Security → Screen & System Audio Recording, then quit and reopen AlachAstroSoft. If AlachAstroSoft is already switched on there, that permission belongs to an earlier build: remove it with −, reopen the app and allow it again.")
                    .font(.callout).foregroundStyle(.secondary)
                HStack {
                    Button("Open Privacy Settings") { ScreenAccess.openSettings() }
                    Spacer()
                    Button("Try again") { Task { await store.chooseWindow() } }
                }
            } else if store.windows.isEmpty {
                Text("No windows found. Open ASICap with its preview showing, then try again.").foregroundStyle(.secondary)
                Button("Try again") { Task { await store.chooseWindow() } }
            } else {
                Text("Choose the capture program's preview window. It keeps the camera; this app reads the picture a few times a second.")
                    .font(.callout).foregroundStyle(.secondary)
                List(store.windows.filter { !$0.isSimulator }, selection: $pick) { w in
                    HStack {
                        Image(systemName: w.preferred ? "camera.aperture" : "macwindow").foregroundStyle(w.preferred ? Theme.astro : .secondary)
                        VStack(alignment: .leading) {
                            Text(w.app).font(.callout.weight(.medium))
                            if !w.title.isEmpty { Text(w.title).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                        }
                        Spacer()
                        Text("\(Int(w.size.width)) × \(Int(w.size.height))").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                    .tag(w.id)
                }
                .frame(minHeight: 220)
            }
            HStack {
                Button("Practise on a simulator window") {
                    dismiss()
                    Task { await store.openSimulatorWindow() }
                }
                .help("A simulated telescope in a window of this app, read through the same live capture as ASICap")
                .disabled(store.needsPermission)
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Start") {
                    if let id = pick, let w = store.windows.first(where: { $0.id == id }) {
                        dismiss()
                        Task { await store.startLive(w) }
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(pick == nil)
            }
        }
        .padding(20)
        .frame(width: 520)
        .onAppear { pick = store.windows.first(where: \.preferred)?.id }
    }
}

/// Drag a rectangle on the stage to choose the measured region of the live window.
struct RegionDragLayer: View {
    @Environment(CollimateStore.self) private var store
    @State private var start: CGPoint?
    @State private var end: CGPoint?

    var body: some View {
        ZStack {
            Color.black.opacity(0.25)
            if let a = start, let b = end {
                Rectangle()
                    .path(in: CGRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(a.x - b.x), height: abs(a.y - b.y)))
                    .stroke(Theme.runOnPlate, style: StrokeStyle(lineWidth: 1.5, dash: [5, 4]))
            }
            Text("Drag around the star").font(.callout).padding(8).glassEffect(.regular, in: .capsule)
                .frame(maxHeight: .infinity, alignment: .bottom).padding(.bottom, 60)
        }
        .contentShape(Rectangle())
        .gesture(DragGesture(minimumDistance: 3)
            .onChanged { v in start = v.startLocation; end = v.location }
            .onEnded { v in
                let a = store.camera.toImage(v.startLocation), b = store.camera.toImage(v.location)
                store.setRegion(from: a, to: b)
                start = nil; end = nil
            })
    }
}

/// Lets one frame at a time through to the service; others are skipped.
final class PushGate: @unchecked Sendable {
    private let lock = NSLock()
    private var busy = false
    func enter() -> Bool { lock.withLock { if busy { return false }; busy = true; return true } }
    func leave() { lock.withLock { busy = false } }
}
