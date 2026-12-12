import AppKit
import SwiftUI

/// The camera's live numbers and preview, apart from `CaptureStore` so that only the small views that show them
/// (stage, HUDs, histogram, "Now" rows) are redrawn while the camera runs, not the whole Capture tab
/// (docs/design/performance.md, step 4). Each property is set only when its value changed.
@MainActor @Observable
final class CaptureLive {
    /// Counters (fps, frames, dropped, temperature): at most `counterInterval` apart, as nobody reads faster.
    fileprivate(set) var counters = CaptureStats()
    /// Preview analysis (histogram, peak, target, sharpness, size): once per new preview frame.
    fileprivate(set) var frame = CaptureStats()
    fileprivate(set) var recording: RecordingStats?
    fileprivate(set) var image: NSImage?
    fileprivate(set) var hasTarget = false
    /// Seeing trace (sharpness over two minutes), appended at most every 0.1 s.
    fileprivate(set) var seeing: [SeeingPoint] = []
    fileprivate(set) var roiMoves = 0
    static let counterInterval = 0.2
}

/// Phase 8a: the Capture tab's state. One camera at a time, shared with Collimate's camera source;
/// the camera is open only while someone uses it (`users`) and released on quit.
@MainActor @Observable
final class CaptureStore {
    let service: DerotService
    let stage = StageCamera()
    var cameras: [CameraInfo] = []
    var sdkNote: String?
    var sdks: [SDKStatus] = []
    /// Camera SDKs downloaded for the user (QHY, SVBONY): progress or outcome per vendor.
    var sdkDownloads: [CameraVendor: String] = [:]
    private var downloading: Set<CameraVendor> = []
    private var usbSeen: Set<Int> = []
    var selectedID: String? { didSet { if selectedID != oldValue { loadCameraSettings() } } }
    /// Settings and presets belong to the selected camera model (`CameraInfo.settingsKey`).
    private(set) var settingsKey: String?
    var settings = CameraSettings.load() {
        didSet {
            controller?.update(settings); settings.save(for: settingsKey)
        }
    }
    var stretch = false { didSet { controller?.stretch = stretch } }
    private(set) var controller: CameraController?
    private(set) var ranges: [CamControl: ControlRange] = [:]
    /// Live numbers and preview (observed on their own; views read them through small leaf views).
    let live = CaptureLive()
    /// The latest snapshot of the camera, every field current (for code and checks; not observed: views read `live`).
    @ObservationIgnored private(set) var stats = CaptureStats()
    /// True while a recording runs (set only when it changes, so the toolbar and inspector are not redrawn per frame).
    private(set) var isRecording = false
    /// Focus helper (Phase 10b): lucky-peak sharpness meter and focus runs.
    let focus = FocusMeter()
    var image: NSImage? { live.image }
    var pixelSize: CGSize = .zero
    var error: String?
    var opening = false
    // recording (8b)
    @ObservationIgnored weak var equipment: EquipmentStore?
    var target = UserDefaults.standard.string(forKey: "captureTarget") ?? "Saturn" {
        didSet {
            UserDefaults.standard.set(target, forKey: "captureTarget")
            if target != oldValue, !isRecording { applyPreset(target) }
        }
    }
    /// Last settings used to record each target (seeded with sensible planet defaults).
    var presets: [String: CapturePreset] = CapturePreset.load()
    /// Run ingest + grading on each finished recording (Stack tab shows the result).
    var autoIngest = UserDefaults.standard.bool(forKey: "captureAutoIngest") {
        didSet { UserDefaults.standard.set(autoIngest, forKey: "captureAutoIngest") }
    }
    var ingestNotes: [String: String] = [:]
    /// Disc sizes (and altitudes when a site is set) for the active equipment setup, now.
    var planets: EqPlanets?
    private var planetsLoaded = Date.distantPast
    /// Sharpness of the planet over the last two minutes (seeing indicator).
    var seeing: [SeeingPoint] { live.seeing }
    private var lastSeeing = Date.distantPast
    var root = UserDefaults.standard.string(forKey: "captureRoot") ?? (NSHomeDirectory() + "/ASICAP") {
        didSet { UserDefaults.standard.set(root, forKey: "captureRoot") }
    }
    var limitKind = UserDefaults.standard.string(forKey: "captureLimitKind") ?? "frames" {
        didSet { UserDefaults.standard.set(limitKind, forKey: "captureLimitKind") }
    }
    var limitFrames = UserDefaults.standard.object(forKey: "captureLimitFrames") as? Int ?? 5000 {
        didSet { UserDefaults.standard.set(limitFrames, forKey: "captureLimitFrames") }
    }
    var limitSeconds = UserDefaults.standard.object(forKey: "captureLimitSeconds") as? Double ?? 60 {
        didSet { UserDefaults.standard.set(limitSeconds, forKey: "captureLimitSeconds") }
    }
    /// Keep the planet centred by moving the ROI on the sensor as it drifts.
    var follow = UserDefaults.standard.object(forKey: "captureFollow") as? Bool ?? true {
        didSet { UserDefaults.standard.set(follow, forKey: "captureFollow") }
    }
    var recordings: [RecordingStats] = []
    var roiMoves: Int { live.roiMoves }
    private var lastMove = Date.distantPast
    static let targets = ["Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Moon", "Sun", "Other"]
    private var users: Set<String> = []
    private var poller: Task<Void, Never>?
    private var fitted = false
    @ObservationIgnored private var lastCounters = Date.distantPast
    @ObservationIgnored private var lastCGImage: CGImage?

    init(service: DerotService) { self.service = service }

    var isRunning: Bool { controller != nil }
    var info: CameraInfo? { controller?.device.info ?? cameras.first { $0.id == selectedID } }

    /// Cameras on USB from every SDK that loads, then the simulated ones. A QHY or SVBONY camera whose SDK is
    /// missing gets it downloaded first (CameraSDKInstaller).
    func refresh() async {
        await installMissingSDKs()
        let found = await Task.detached { CameraRegistry.discover() }.value
        sdks = found.sdks
        sdkNote = found.sdks.map(\.note).joined(separator: " · ")
        cameras = found.cameras
        if selectedID == nil || !cameras.contains(where: { $0.id == selectedID }) { selectedID = cameras.first?.id }
        else { loadCameraSettings() }
    }

    func installMissingSDKs() async {
        let (usb, missing) = await Task.detached { () -> (Set<Int>, [CameraSDKDownloads.Item]) in
            let u = CameraSDKInstaller.usbVendors()
            return (u, CameraSDKInstaller.missing(usb: u))
        }.value
        usbSeen = usb
        for item in missing where !downloading.contains(item.vendor) {
            downloading.insert(item.vendor)
            defer { downloading.remove(item.vendor) }
            let mb = String(format: "%.0f MB", Double(item.bytes) / 1e6)
            sdkDownloads[item.vendor] = "\(item.vendor.displayName) camera found: downloading the \(item.title) (\(mb))…"
            do {
                try await CameraSDKInstaller.install(item)
                sdkDownloads[item.vendor] = "\(item.title) installed (downloaded from github.com/indilib/indi-3rdparty, checksum verified)"
            } catch {
                sdkDownloads[item.vendor] = "\(item.vendor.displayName) camera found, but its SDK could not be downloaded: \(error.localizedDescription). Connect to the internet and press Find cameras."
            }
        }
    }

    /// Looks for cameras again when something is plugged in or out (USB vendor ids change), while idle.
    func watchUSB() async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(3))
            guard !isRunning, !opening, downloading.isEmpty else { continue }
            let now = await Task.detached { CameraSDKInstaller.usbVendors() }.value
            if now != usbSeen { usbSeen = now; await refresh() }
        }
    }

    /// Switches settings and per-target presets to the selected camera's model (first time: before-9a settings
    /// for ZWO and the simulator, defaults for other vendors).
    private func loadCameraSettings() {
        guard let info = cameras.first(where: { $0.id == selectedID }), info.settingsKey != settingsKey else { return }
        settingsKey = info.settingsKey
        presets = CapturePreset.load(for: info)
        settings = CameraSettings.load(for: info)
    }

    /// Opens the camera for `user` ("capture", "collimate"); the first user starts video.
    func acquire(_ user: String, camera id: String? = nil) async {
        if let id { if id != selectedID, controller != nil { await release(all: true) }; selectedID = id }
        users.insert(user)
        guard controller == nil, !opening else { return }
        if cameras.isEmpty { await refresh() }
        guard let info = cameras.first(where: { $0.id == selectedID }) else { error = "No camera"; users.remove(user); return }
        opening = true; defer { opening = false }
        let s = settings
        do {
            let dev = try CameraRegistry.device(info)
            let c = try await Task.detached { try CameraController(device: dev, settings: s) }.value
            c.stretch = stretch
            c.onRecorded = { [weak self] r in Task { @MainActor in self?.recorded(r) } }
            controller = c
            ranges = c.ranges
            error = nil; fitted = false
            c.start()
            startPolling()
        } catch {
            self.error = error.localizedDescription
            users.remove(user)
        }
    }

    func release(_ user: String) async {
        users.remove(user)
        if users.isEmpty { await release(all: true) }
    }

    func release(all: Bool) async {
        users.removeAll()
        poller?.cancel(); poller = nil
        if let c = controller {
            controller = nil
            await Task.detached { c.stop() }.value
        }
        stats = CaptureStats()
        live.counters = CaptureStats(); live.frame = CaptureStats(); live.recording = nil; live.hasTarget = false
        live.image = nil; lastCGImage = nil
        if isRecording { isRecording = false }
    }

    func uses(_ user: String) -> Bool { users.contains(user) }

    // MARK: presets, planets, seeing (8c)

    func applyPreset(_ t: String) {
        guard let p = presets[t] ?? CapturePreset.defaults[t] else { return }
        var st = settings
        if st.width >= (info?.maxWidth ?? 1936), p.width < st.width { st.centerX = 0.5; st.centerY = 0.5 }   // from full sensor: start in the middle
        st.exposureUs = p.exposureUs; st.gain = p.gain; st.width = p.width; st.height = p.height; st.raw16 = p.raw16
        settings = st
        limitKind = p.limitKind; limitFrames = p.limitFrames; limitSeconds = p.limitSeconds
    }

    func rememberPreset() {
        presets[target] = CapturePreset(exposureUs: settings.exposureUs, gain: settings.gain, width: settings.width,
                                        height: settings.height, raw16: settings.raw16, limitKind: limitKind,
                                        limitFrames: limitFrames, limitSeconds: limitSeconds)
        CapturePreset.save(presets, for: settingsKey)
    }

    func resetPreset() {
        presets[target] = nil
        CapturePreset.save(presets, for: settingsKey)
        applyPreset(target)
    }

    func loadPlanets(force: Bool = false) async {
        guard force || Date().timeIntervalSince(planetsLoaded) > 300 else { return }
        planetsLoaded = Date()
        if let eq = equipment, eq.state == nil { await eq.load() }
        planets = try? await service.getJSON("api/equipment/planets", ["setup": equipment?.active ?? ""])
    }

    /// The target's expected equatorial disc diameter in px (equipment setup + ephemeris), for this bin.
    var expectedDiscPx: Double? {
        guard let p = planets?.planets.first(where: { $0.planet == target.lowercased() }) else { return nil }
        return p.discPx / Double(max(settings.bin, 1))
    }

    /// The highest planet above 10° (needs the observing site); nil and a note otherwise.
    func pickHighest() async {
        await loadPlanets(force: true)
        guard planets?.site == true else { error = "No observing site yet: set it in Settings → Site to pick by altitude."; return }
        guard let best = planets?.planets.filter({ ($0.altitudeDeg ?? -90) > 10 }).max(by: { ($0.altitudeDeg ?? -90) < ($1.altitudeDeg ?? -90) })
        else { error = "No planet is more than 10° up now."; return }
        target = best.planet.prefix(1).uppercased() + best.planet.dropFirst()
    }

    /// Recent best sharpness (95th percentile of the last minute) and the current value as a share of it.
    var seeingNow: (value: Double, best: Double)? { Self.seeingNow(seeing) }

    static func seeingNow(_ seeing: [SeeingPoint]) -> (value: Double, best: Double)? {
        guard let last = seeing.last else { return nil }
        let recent = seeing.filter { last.t.timeIntervalSince($0.t) < 60 }.map(\.v).sorted()
        guard recent.count >= 5 else { return nil }
        return (last.v, recent[Int(Double(recent.count - 1) * 0.95)])
    }

    private func noteSeeing() {
        guard let v = stats.sharpness, Date().timeIntervalSince(lastSeeing) >= 0.1 else { return }
        lastSeeing = Date()
        var pts = live.seeing
        pts.append(SeeingPoint(t: lastSeeing, v: v))
        if let first = pts.first, lastSeeing.timeIntervalSince(first.t) > 120 {
            pts.removeFirst(pts.prefix { lastSeeing.timeIntervalSince($0.t) > 120 }.count)
        }
        live.seeing = pts
    }

    /// Records every frame to <root>/<Target>/<YYYY-MM-DD>Z/<YYYY-MM-DD-HHMM_T>-<Target>.ser.
    func record() async {
        if controller == nil { await acquire("capture") }
        guard let c = controller else { return }
        var req = RecordingRequest(target: target, root: URL(fileURLWithPath: (root as NSString).expandingTildeInPath),
                                   limitFrames: limitKind == "frames" ? max(1, limitFrames) : nil,
                                   limitSeconds: limitKind == "seconds" ? max(1, limitSeconds) : nil)
        if let eq = equipment, eq.state == nil { await eq.load() }
        if let eq = equipment, let setup = eq.setups.first(where: { $0.name == eq.active }) {
            req.setup = setup.name
            req.telescope = setup.scope + (setup.barlow > 0 ? String(format: " x%g", setup.barlow) : "")   // SER: 40 chars
            req.instrument = setup.camera
            req.arcsecPerPx = eq.state?.optics[setup.name]?.arcsecPerPx
        }
        if req.instrument.isEmpty { req.instrument = c.device.info.name }
        let st = settings, info = c.device.info
        let meta: [String: Any] = [
            "software": "AlachAstroSoft", "format": "alach-capture-1",
            "camera": info.name, "camera_vendor": info.vendor.rawValue, "camera_model": info.model,
            "camera_simulated": info.simulated, "sdk": CameraRegistry.sdkVersion(info.vendor),
            "bayer": info.bayer ?? "mono", "pixel_um": info.pixelUm, "sensor": [info.maxWidth, info.maxHeight],
            "exposure_ms": Double(st.exposureUs) / 1000, "gain": st.gain, "offset": st.offset, "usb_limit": st.bandwidth,
            "high_speed": st.highSpeed, "bin": st.bin, "flip": ["none", "horizontal", "vertical", "both"][st.flip & 3],
            "white_balance": ["r": st.wbR, "b": st.wbB], "gamma": st.gamma, "roi_follow": follow,
        ]
        do {
            _ = try c.startRecording(req, meta: meta)
            rememberPreset()
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func stopRecording() { controller?.stopRecording() }

    private func recorded(_ r: RecordingStats) {
        recordings.insert(r, at: 0)
        if let e = r.error { error = e }
        if autoIngest, r.error == nil, r.frames > 0 { Task { await ingest(r.path) } }
    }

    /// Ingest + grade one recording (what the Stack tab's Analyse does).
    func ingest(_ path: String) async {
        let j = JobState(title: "Ingest")
        ingestNotes[path] = "ingesting…"
        do {
            try await service.runJob("stack", params: ["captures": .array([.string(path)]), "analyse_only": .bool(true)], into: j)
            ingestNotes[path] = j.finished == "done" ? (j.raw?["status"]?.string ?? "ingested") : "ingest: \(j.text)"
        } catch { ingestNotes[path] = "ingest failed: \(error.localizedDescription)" }
    }

    /// Frames for another consumer ("collimate", "adc") at most every `interval` seconds; nil removes it.
    func setTap(_ key: String, _ interval: Double, _ tap: (@Sendable (RawFrame) -> Void)?) {
        controller?.setTap(key, interval: interval, tap)
    }

    private func startPolling() {
        poller?.cancel()
        poller = Task { [weak self] in
            while !Task.isCancelled {
                self?.pull()
                try? await Task.sleep(for: .milliseconds(40))
            }
        }
    }

    /// Every 40 ms: takes the camera's snapshot and hands on only what changed. The preview image and its analysis
    /// change when the preview queue has made a new frame (~30 a second at most), the counters are shown at 5 Hz,
    /// the recording on every change; nothing is set when the camera sent nothing new.
    private func pull() {
        guard let c = controller else { return }
        let (s, img) = c.snapshot
        stats = s
        if let e = s.error {
            error = e
            Task { await release(all: true) }
            return
        }
        let recordingNow = s.recording.map { !$0.finished } ?? false
        if recordingNow != isRecording { isRecording = recordingNow }
        if s.recording != live.recording { live.recording = s.recording }
        let now = Date(), shown = live.counters
        let changed = s.frames != shown.frames || s.fps != shown.fps || s.dropped != shown.dropped || s.timeouts != shown.timeouts
            || s.restarts != shown.restarts || s.temperature != shown.temperature || s.width != shown.width || s.raw16 != shown.raw16
        if changed, now.timeIntervalSince(lastCounters) >= CaptureLive.counterInterval {
            lastCounters = now
            live.counters = s
        }
        let newFrame = img.map { $0.image !== lastCGImage } ?? false
        if let img, newFrame {
            lastCGImage = img.image
            live.image = NSImage(cgImage: img.image, size: NSSize(width: img.image.width, height: img.image.height))
            live.frame = s
            if (s.target != nil) != live.hasTarget { live.hasTarget = s.target != nil }
            let size = CGSize(width: img.image.width, height: img.image.height)
            if size != pixelSize { pixelSize = size; stage.imageSize = size; fitted = false }
            if !fitted { stage.fit(nil, margin: 0.96); fitted = true }
        }
        guard newFrame else { return }   // follow, seeing and focus work on a new preview frame's analysis
        followTarget()
        noteSeeing()
        if let t = s.targetTime { focus.add(sharpness: s.focusDetail ?? s.sharpness, starHFD: s.starHFD, at: t) }
    }

    /// ROI follow: re-centre when the planet has drifted more than ~6 % of the frame (at most every 0.7 s).
    private func followTarget() {
        guard follow, let t = stats.target, stats.width > 0, Date().timeIntervalSince(lastMove) > 0.7 else { return }
        // only a target seen after the last move took effect: a stale one moved the ROI twice and ran it into a corner
        guard let seen = stats.targetTime, seen.timeIntervalSince(lastMove) > 0.25 else { return }
        let limit = max(12, 0.06 * Double(min(stats.width, stats.height)))
        guard abs(t.x - Double(stats.width) / 2) > limit || abs(t.y - Double(stats.height) / 2) > limit else { return }
        lastMove = Date()
        live.roiMoves += 1
        centreOnTarget()
    }

    /// Moves the ROI so the target sits in the middle (one step; 8b follows continuously).
    func centreOnTarget() {
        guard let t = stats.target, let info, stats.width > 0 else { return }
        let sw = Double(info.maxWidth / settings.bin), sh = Double(info.maxHeight / settings.bin)
        // a flipped frame runs the other way across the sensor
        let fx = settings.flip & 1 != 0 ? -1.0 : 1.0, fy = settings.flip & 2 != 0 ? -1.0 : 1.0
        // an axis the ROI already spans has nothing to move (a full-sensor frame used to push the centre to 0)
        if Double(settings.width) < sw { settings.centerX = min(max(settings.centerX + fx * (t.x - Double(stats.width) / 2) / sw, 0), 1) }
        if Double(settings.height) < sh { settings.centerY = min(max(settings.centerY + fy * (t.y - Double(stats.height) / 2) / sh, 0), 1) }
    }
}
