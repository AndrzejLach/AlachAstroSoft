import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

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

    static let accept = OpenAccept(folders: true, types: OpenAccept.images + OpenAccept.captures)

    /// The left panel's open control: a folder is watched; one frame or short SER/AVI is measured
    /// now (with no source open yet, its folder becomes the watched one).
    func openInput(_ p: String) async {
        if isDirectory(p) { await openFolder(p); return }
        let dir = URL(fileURLWithPath: p).deletingLastPathComponent().path
        if state?.source.isEmpty ?? true { await openFolder(dir) }
        await analyse(p)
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

/// Lets one frame at a time through to the service; others are skipped.
final class PushGate: @unchecked Sendable {
    private let lock = NSLock()
    private var busy = false
    func enter() -> Bool { lock.withLock { if busy { return false }; busy = true; return true } }
    func leave() { lock.withLock { busy = false } }
}
