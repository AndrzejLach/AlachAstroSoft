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

// MARK: - view

struct CaptureView: View {
    @Environment(CaptureStore.self) private var store
    @Environment(AdcStore.self) private var adc
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    var body: some View {
        NavigationSplitView {
            CaptureSidebar().navigationSplitViewColumnWidth(min: 230, ideal: 260)
        } detail: {
            VStack(spacing: 0) {
                CaptureStage()
                .overlay {
                    if !store.isRunning {
                        ContentUnavailableView {
                            Label("Capture", systemImage: "camera.aperture")
                        } description: {
                            Text(store.cameras.isEmpty ? "Looking for cameras…"
                                 : "Live preview straight from the camera. Close ASICap first: only one program can hold the camera.")
                        } actions: {
                            Button(store.opening ? "Opening…" : "Start preview") { Task { await store.acquire("capture") } }
                                .buttonStyle(.glassProminent)
                                .disabled(store.selectedID == nil || store.opening)
                        }
                    }
                }
                .overlay(alignment: .topTrailing) { ZoomControls(camera: store.stage, fitRect: nil).padding(14) }
                .overlay(alignment: .topLeading) { if store.isRunning { RateHUD().padding(14) } }
                .overlay(alignment: .bottom) { LiveRecordingHUD() }
                .overlay(alignment: .top) {
                    if let e = store.error { ErrorBanner(text: e) { store.error = nil }.padding(.horizontal, 80) }
                }
                if store.isRunning, store.focus.on {
                    FocusPanel().frame(height: 150).padding(.horizontal, 16).padding(.vertical, 10)
                } else if store.isRunning, adc.isOpen {
                    AdcPanel().frame(height: 180).padding(.horizontal, 16).padding(.vertical, 10)
                } else if store.isRunning {
                    CaptureMeters()
                    .frame(height: 120).padding(.horizontal, 16).padding(.vertical, 10)
                }
            }
            .inspector(isPresented: $showInspector) {
                CaptureInspector().inspectorColumnWidth(min: 290, ideal: 320, max: 420)
            }
        }
        .navigationTitle("Capture")
        .navigationSubtitle(store.info.map { $0.name } ?? "")
        .toolbar {
            ToolbarItemGroup(placement: .navigation) {
                Button { Task { await store.refresh() } } label: { Label("Find cameras", systemImage: "arrow.clockwise") }
                    .help("Look for cameras again (plug in, or close ASICap)")
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                if store.isRecording {
                    Button { store.stopRecording() } label: { Label("Stop recording", systemImage: "stop.fill") }
                        .tint(.red)
                        .help("Stop and finish the SER file now")
                } else {
                    Button { Task { await store.record() } } label: { Label("Record", systemImage: "record.circle") }
                        .tint(.red)
                        .help("Record every frame to a SER file in \(store.root)/\(store.target)")
                        .disabled(store.selectedID == nil || store.opening)
                }
                if store.isRunning {
                    Button { Task { if adc.isOpen { await adc.close() }; await store.release(all: true) } } label: { Label("Stop", systemImage: "stop.circle") }
                        .help("Stop the preview and release the camera")
                } else {
                    Button { Task { await store.acquire("capture") } } label: { Label("Preview", systemImage: "play.circle") }
                        .help("Open the camera and start the live preview")
                        .disabled(store.selectedID == nil || store.opening)
                }
                Toggle(isOn: Binding(get: { store.focus.on }, set: { store.focus.on = $0 })) {
                    Label("Focus helper", systemImage: "scope")
                }
                .help("Live focus meter: the sharpest moments of the last 2.5 s, with a focus run to find the best position")
                Toggle(isOn: Binding(get: { app.nightVision }, set: { app.nightVision = $0 })) {
                    Label("Night vision", systemImage: "moon.stars")
                }
                .help("Red-on-black display that keeps your dark adaptation")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Controls", systemImage: "sidebar.trailing") }
            }
        }
        .task {
            if store.cameras.isEmpty { await store.refresh() }
            await store.loadPlanets()
            await store.watchUSB()
        }
    }
}

/// The live preview and the target over it: the only part of the stage redrawn per preview frame.
struct CaptureStage: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let live = store.live
        ImageStage(image: live.image, pixelSize: store.pixelSize, camera: store.stage) { cam in
            if store.isRunning {
                TargetOverlay(target: live.frame.target, size: store.pixelSize, expected: store.expectedDiscPx, camera: cam)
            }
        }
    }
}

/// Recording progress over the stage, while a recording runs.
struct LiveRecordingHUD: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        if let r = store.live.recording, !r.finished { RecordingHUD(r: r).padding(.bottom, 16) }
    }
}

/// Histogram and seeing trace under the stage.
struct CaptureMeters: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let live = store.live
        HStack(alignment: .top, spacing: 20) {
            HistogramView(hist: live.frame.histogram, peakPct: live.frame.peakPct, saturatedPct: live.frame.saturatedPct)
            SeeingTrace(points: live.seeing, now: CaptureStore.seeingNow(live.seeing))
        }
    }
}

/// The sidebar's "Now" rows (counters at 5 Hz).
struct CaptureNowRows: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let s = store.live.counters
        LabeledContent("Frames") { Text("\(s.frames)").monospacedDigit() }
        LabeledContent("Rate") { Text(String(format: "%.1f fps", s.fps)).monospacedDigit() }
        LabeledContent("Dropped") { Text("\(s.dropped)").monospacedDigit() }
        if s.restarts > 0 { LabeledContent("Video restarts") { Text("\(s.restarts)").monospacedDigit() } }
        if let t = s.temperature { LabeledContent("Sensor") { Text(String(format: "%.1f °C", t)).monospacedDigit() } }
        if store.uses("collimate") { Label("Also feeding Collimate", systemImage: "scope").font(.caption) }
        if store.live.roiMoves > 0 { LabeledContent("ROI moves") { Text("\(store.live.roiMoves)").monospacedDigit() } }
    }
}

/// fps, frame count and dropped frames over the stage.
struct RateHUD: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let s = store.live.counters
        VStack(alignment: .leading, spacing: 2) {
            Text(String(format: "%.0f fps", s.fps)).font(Theme.brand(24, .semibold).monospacedDigit())
            HStack(spacing: 8) {
                Text("\(s.width) × \(s.height)")
                Text(s.raw16 ? "RAW16" : "RAW8")
                if let t = s.temperature { Text(String(format: "%.1f °C", t)) }
            }
            .font(.caption.monospacedDigit())
            if s.dropped > 0 || s.timeouts > 0 {
                Text("dropped \(s.dropped) · timeouts \(s.timeouts)").font(.caption.monospacedDigit()).foregroundStyle(Theme.run)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .glassEffect(.regular, in: .rect(cornerRadius: 14))
        .help("Frames per second arriving from the camera, the ROI and bit depth; dropped = frames the camera's own buffer lost")
    }
}

/// Recording progress over the stage.
struct RecordingHUD: View {
    let r: RecordingStats

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "record.circle.fill").foregroundStyle(.red).symbolEffect(.pulse)
            VStack(alignment: .leading, spacing: 2) {
                Text("\(r.frames) frames · \(String(format: "%.1f s", r.seconds))").font(.callout.monospacedDigit().weight(.semibold))
                Text(String(format: "%.0f MB/s", r.mbPerSecond) + (r.dropped > 0 ? " · \(r.dropped) dropped" : ""))
                    .font(.caption.monospacedDigit()).foregroundStyle(r.dropped > 0 ? Theme.run : .secondary)
            }
            if let p = r.progress { ProgressView(value: p).frame(width: 140) }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .glassEffect(.regular.tint(.red.opacity(0.15)), in: .capsule)
    }
}

/// Crosshair at the frame centre and the detected target (its equivalent-area circle).
struct TargetOverlay: View {
    let target: FrameTarget?
    let size: CGSize
    var expected: Double?     // expected equatorial diameter, px
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        Canvas { ctx, _ in
            let c = t.toView(Double(size.width) / 2 - 0.5, Double(size.height) / 2 - 0.5)
            var cross = Path()
            cross.move(to: CGPoint(x: c.x - 12, y: c.y)); cross.addLine(to: CGPoint(x: c.x + 12, y: c.y))
            cross.move(to: CGPoint(x: c.x, y: c.y - 12)); cross.addLine(to: CGPoint(x: c.x, y: c.y + 12))
            ctx.stroke(cross, with: .color(Theme.astroOnPlate.opacity(0.6)), lineWidth: 1)
            if let g = target {
                let p0 = t.toView(g.x - g.radius, g.y - g.radius), p1 = t.toView(g.x + g.radius, g.y + g.radius)
                ctx.stroke(Path(ellipseIn: CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y)),
                           with: .color(Theme.astroOnPlate.opacity(0.5)), style: StrokeStyle(lineWidth: 1, dash: [5, 4]))
            }
            if let d = expected, d > 4 {   // the globe the equipment setup predicts, on the target (or the centre)
                let cx = target?.x ?? Double(size.width) / 2 - 0.5, cy = target?.y ?? Double(size.height) / 2 - 0.5
                let p0 = t.toView(cx - d / 2, cy - d / 2), p1 = t.toView(cx + d / 2, cy + d / 2)
                ctx.stroke(Path(ellipseIn: CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y)),
                           with: .color(Theme.runOnPlate.opacity(0.7)), style: StrokeStyle(lineWidth: 1, dash: [2, 4]))
            }
        }
        .allowsHitTesting(false)
    }
}

struct SeeingPoint: Sendable, Equatable { let t: Date; let v: Double }

/// Sharpness of the planet over the last two minutes: peaks are moments of good seeing.
struct SeeingTrace: View {
    let points: [SeeingPoint]
    let now: (value: Double, best: Double)?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Seeing").font(.caption.weight(.semibold))
                Spacer()
                if let n = now, n.best > 0 {
                    let pct = n.value / n.best * 100
                    Text(String(format: "%.0f %% of the last minute's best", pct)).font(.caption.monospacedDigit())
                        .foregroundStyle(pct >= 90 ? Theme.astro : .secondary)
                }
            }
            Canvas { ctx, size in
                guard let last = points.last, points.count > 1 else { return }
                let vs = points.map(\.v), hi = vs.max() ?? 1, lo = vs.min() ?? 0
                let top = hi + (hi - lo) * 0.1, bottom = max(0, lo - (hi - lo) * 0.3), span = 120.0
                func yOf(_ v: Double) -> CGFloat { size.height * CGFloat(1 - (v - bottom) / max(top - bottom, 1e-6)) }
                var p = Path()
                for (i, pt) in points.enumerated() {
                    let x = size.width * CGFloat(1 - last.t.timeIntervalSince(pt.t) / span)
                    let y = yOf(pt.v)
                    if i == 0 { p.move(to: CGPoint(x: x, y: y)) } else { p.addLine(to: CGPoint(x: x, y: y)) }
                }
                ctx.stroke(p, with: .color(Theme.astro.opacity(0.85)), lineWidth: 1.2)
                if let n = now {
                    let y = yOf(n.best)
                    var m = Path(); m.move(to: CGPoint(x: 0, y: y)); m.addLine(to: CGPoint(x: size.width, y: y))
                    ctx.stroke(m, with: .color(Theme.astro.opacity(0.4)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
            }
        }
        .frame(width: 300)
        .help("Detail on the planet (Laplacian / brightness) over the last 2 minutes. Peaks = steady air; record when it rises. Dashed: the last minute's best")
    }
}

/// Raw histogram per colour, log counts, with the 50–70 % target band for planets.
struct HistogramView: View {
    let hist: [[Int]]
    let peakPct: Double
    let saturatedPct: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Histogram").font(.caption.weight(.semibold))
                Spacer()
                Text(String(format: "peak %.0f %%", peakPct)).font(.caption.monospacedDigit())
                    .foregroundStyle(peakPct > 85 ? Theme.run : peakPct >= 50 && peakPct <= 70 ? Theme.astro : .secondary)
                if saturatedPct > 0.001 {
                    Text(String(format: "· %.2f %% clipped", saturatedPct)).font(.caption.monospacedDigit()).foregroundStyle(Theme.run)
                }
            }
            Canvas { ctx, size in
                let band = CGRect(x: size.width * 0.5, y: 0, width: size.width * 0.2, height: size.height)
                ctx.fill(Path(band), with: .color(Theme.astro.opacity(0.10)))
                let colours: [Color] = hist.count == 3 ? [.red, .green, Color(hex: 0x4F8BFF)] : [Theme.ink]
                let top = log(Double((hist.flatMap { $0.dropFirst(2) }.max() ?? 1) + 1))
                for (k, h) in hist.enumerated() {
                    var p = Path()
                    for (i, c) in h.enumerated() {
                        let x = size.width * CGFloat(i) / 255
                        let y = size.height * (1 - CGFloat(log(Double(c) + 1) / max(top, 1)))
                        if i == 0 { p.move(to: CGPoint(x: x, y: y)) } else { p.addLine(to: CGPoint(x: x, y: y)) }
                    }
                    ctx.stroke(p, with: .color(colours[k].opacity(0.85)), lineWidth: 1.2)
                }
                let px = size.width * CGFloat(peakPct / 100)
                var m = Path(); m.move(to: CGPoint(x: px, y: 0)); m.addLine(to: CGPoint(x: px, y: size.height))
                ctx.stroke(m, with: .color(Theme.run.opacity(0.8)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
            }
        }
        .help("Raw levels from the camera (before any display stretch). Planets: keep the peak in the shaded 50–70 % band")
    }
}

struct CaptureSidebar: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        List {
            Section("Camera") {
                ForEach(store.cameras) { c in
                    Button {
                        Task {
                            if store.isRunning, c.id != store.selectedID { await store.acquire("capture", camera: c.id) }
                            else { store.selectedID = c.id }
                        }
                    } label: {
                        HStack {
                            Image(systemName: c.simulated ? "cube.transparent" : "camera")
                            VStack(alignment: .leading) {
                                Text(c.name).lineLimit(1)
                                Text("\(c.maxWidth) × \(c.maxHeight) · \(String(format: "%.2f", c.pixelUm)) µm · \(c.bayer ?? "mono")")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if c.id == store.selectedID { Image(systemName: "checkmark").foregroundStyle(Theme.astro) }
                        }
                    }
                    .buttonStyle(.plain)
                }
                ForEach(store.sdkDownloads.sorted { $0.key.rawValue < $1.key.rawValue }, id: \.key) { _, note in
                    Label(note, systemImage: "arrow.down.circle").font(.caption).foregroundStyle(.secondary)
                }
                if let n = store.sdkNote { Text(n).font(.caption).foregroundStyle(.secondary) }
            }
            if store.isRunning {
                Section("Now") { CaptureNowRows() }
            }
            if !store.recordings.isEmpty {
                Section("Recorded") {
                    ForEach(store.recordings, id: \.path) { r in
                        Button { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: r.path)]) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(URL(fileURLWithPath: r.path).lastPathComponent).lineLimit(1).truncationMode(.middle)
                                Text("\(r.frames) frames · \(String(format: "%.0f s", r.seconds))" + (r.dropped > 0 ? " · \(r.dropped) dropped" : ""))
                                    .font(.caption.monospacedDigit()).foregroundStyle(r.dropped > 0 || r.error != nil ? Theme.run : .secondary)
                                if let n = store.ingestNotes[r.path] { Text(n).font(.caption).foregroundStyle(.secondary).lineLimit(2) }
                            }
                        }
                        .buttonStyle(.plain)
                        .help("Show in Finder")
                    }
                }
            }
        }
    }
}

struct CaptureInspector: View {
    @Environment(CaptureStore.self) private var store
    @Environment(AppModel.self) private var app

    private func range(_ c: CamControl, _ lo: Int, _ hi: Int) -> ClosedRange<Double> {
        let r = store.ranges[c]
        return Double(r?.min ?? lo)...Double(max(r?.max ?? hi, (r?.min ?? lo) + 1))
    }

    var body: some View {
        @Bindable var store = store
        Form {
            Section("Record") {
                HStack {
                    Picker("Target", selection: $store.target) {
                        ForEach(CaptureStore.targets, id: \.self) { Text($0).tag($0) }
                    }
                    Button("Highest") { Task { await store.pickHighest() } }
                        .help("Pick the planet highest in the sky now (needs your observing site)")
                }
                if store.planets?.site == false {
                    HStack {
                        Text("No observing site: altitudes unknown").font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Button("Set site…") { app.openSettings("site") }.controlSize(.small)
                    }
                }
                if let p = store.planets?.planets.first(where: { $0.planet == store.target.lowercased() }) {
                    Text(String(format: "%.1f″ → %.0f px across", p.diameterArcsec, p.discPx / Double(max(store.settings.bin, 1)))
                         + (p.altitudeDeg.map { String(format: " · %.0f° up", $0) } ?? "")
                         + (store.target == "Saturn" ? String(format: " (rings ≈ %.0f px)", p.discPx * 2.25 / Double(max(store.settings.bin, 1))) : ""))
                        .font(.caption).foregroundStyle(.secondary)
                        .help("From the active equipment setup and the ephemeris now; drawn as the orange dashed circle")
                }
                HStack {
                    Text(store.presets[store.target] != nil ? "Uses your last \(store.target) settings" : "\(store.target) defaults")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Reset") { store.resetPreset() }.controlSize(.small)
                        .disabled(store.presets[store.target] == nil)
                        .help("Back to the built-in defaults for this target")
                }
                Picker("Limit", selection: $store.limitKind) {
                    Text("Frames").tag("frames"); Text("Seconds").tag("seconds"); Text("None").tag("none")
                }
                .pickerStyle(.segmented)
                if store.limitKind == "frames" {
                    LabeledContent("Frames") {
                        TextField("", value: $store.limitFrames, format: .number).labelsHidden()
                            .frame(width: 90).multilineTextAlignment(.trailing)
                    }
                } else if store.limitKind == "seconds" {
                    LabeledContent("Seconds") {
                        TextField("", value: $store.limitSeconds, format: .number).labelsHidden()
                            .frame(width: 90).multilineTextAlignment(.trailing)
                    }
                }
                LabeledContent("Folder") {
                    HStack {
                        Text((store.root as NSString).abbreviatingWithTildeInPath).lineLimit(1).truncationMode(.middle)
                        Button("Choose…") { if let d = chooseFolder(prompt: "Use") { store.root = d } }
                    }
                }
                .help("Recordings go to <folder>/<Target>/<date>Z/<date-HHMM_T>-<Target>.ser, like ASICap")
                Toggle("Follow the planet", isOn: $store.follow)
                    .help("Move the ROI on the sensor to keep the planet centred as it drifts (preview and recording)")
                Toggle("Ingest + grade each recording", isOn: $store.autoIngest)
                    .help("When a recording ends, find and grade the planet in every frame (like the Stack tab's Analyse), ready to stack")
            }
            .disabled(store.isRecording)
            AdcSection()
            Section("Exposure") {
                LabeledContent("Exposure") {
                    HStack {
                        TextField("", value: Binding(get: { Double(store.settings.exposureUs) / 1000 },
                                                       set: { store.settings.exposureUs = max(1, Int(($0 * 1000).rounded())) }),
                                  format: .number.precision(.fractionLength(0...3)))
                            .labelsHidden().frame(width: 70).multilineTextAlignment(.trailing)
                        Text("ms").foregroundStyle(.secondary)
                        Stepper("", value: Binding(get: { Double(store.settings.exposureUs) / 1000 },
                                                   set: { store.settings.exposureUs = max(1, Int(($0 * 1000).rounded())) }),
                                in: 0.032...2000, step: 1).labelsHidden()
                    }
                }
                .help("Planets: short enough to freeze the seeing (5–20 ms), long enough for a 50–70 % histogram peak")
                LabeledContent("Gain") {
                    HStack {
                        SteppedSlider(value: Binding(get: { Double(store.settings.gain) }, set: { store.settings.gain = Int($0) }),
                                      range: range(.gain, 0, 600), step: 1)
                        Text("\(store.settings.gain)").monospacedDigit().frame(width: 36, alignment: .trailing)
                    }
                }
                LabeledContent("Offset") {
                    Stepper("\(store.settings.offset)", value: $store.settings.offset, in: Int(range(.offset, 0, 255).lowerBound)...Int(range(.offset, 0, 255).upperBound))
                        .monospacedDigit()
                }
                .help("Black level (ASICap's Brightness): just high enough that no pixel sits at 0")
            }
            Section("Frame") {
                if store.isRecording { Text("Frame size and bit depth are fixed while recording.").font(.caption).foregroundStyle(.secondary) }
                Picker("ROI", selection: Binding(get: { RoiPreset.of(store.settings, store.info) },
                                                 set: { p in
                                                     let s = p.size(store.info)
                                                     if RoiPreset.of(store.settings, store.info) == .full { store.settings.centerX = 0.5; store.settings.centerY = 0.5 }
                                                     store.settings.width = s.0; store.settings.height = s.1
                                                 })) {
                    ForEach(RoiPreset.allCases) { Text($0.label).tag($0) }
                }
                .help("Region of interest: smaller = faster. 480 × 480 fits Saturn and Jupiter at your scale")
                .disabled(store.isRecording)
                Picker("Bit depth", selection: $store.settings.raw16) {
                    Text("RAW8").tag(false)
                    Text("RAW16").tag(true).disabled(!(store.info?.raw16 ?? false))
                }
                .pickerStyle(.segmented)
                .disabled(store.isRecording)
                if (store.info?.bins.count ?? 1) > 1 {
                    Picker("Bin", selection: $store.settings.bin) {
                        ForEach(store.info?.bins ?? [1], id: \.self) { Text("\($0) × \($0)").tag($0) }
                    }
                }
                Picker("Flip", selection: $store.settings.flip) {
                    Text("None").tag(0); Text("Horizontal").tag(1); Text("Vertical").tag(2); Text("Both").tag(3)
                }
                Button("Centre on the planet", systemImage: "scope") { store.centreOnTarget() }
                    .disabled(!store.live.hasTarget)
                    .help("Move the ROI on the sensor so the planet is in the middle")
            }
            Section("USB") {
                LabeledContent("USB limit") {
                    HStack {
                        SteppedSlider(value: Binding(get: { Double(store.settings.bandwidth) }, set: { store.settings.bandwidth = Int($0) }),
                                      range: range(.bandwidth, 40, 100), step: 1)
                        Text("\(store.settings.bandwidth)").monospacedDigit().frame(width: 30, alignment: .trailing)
                    }
                }
                if store.ranges[.highSpeed] != nil {
                    Toggle("High speed mode", isOn: $store.settings.highSpeed)
                        .help("Faster readout at 10-bit (ZWO): more fps, slightly more noise")
                }
            }
            if store.info?.bayer != nil {
                Section("White balance") {
                    LabeledContent("Red") {
                        SteppedSlider(value: Binding(get: { Double(store.settings.wbR) }, set: { store.settings.wbR = Int($0) }), range: range(.wbR, 1, 99), step: 1)
                    }
                    LabeledContent("Blue") {
                        SteppedSlider(value: Binding(get: { Double(store.settings.wbB) }, set: { store.settings.wbB = Int($0) }), range: range(.wbB, 1, 99), step: 1)
                    }
                }
            }
            Section("Display") {
                Toggle("Stretch preview", isOn: $store.stretch)
                    .help("Brighten the preview only; recorded data are never stretched")
            }
        }
        .formStyle(.grouped)
    }
}

enum RoiPreset: String, CaseIterable, Identifiable {
    case r320, r480, r640, r800, full, custom
    var id: String { rawValue }
    var label: String {
        switch self {
        case .r320: "320 × 320"
        case .r480: "480 × 480"
        case .r640: "640 × 640"
        case .r800: "800 × 800"
        case .full: "Full sensor"
        case .custom: "Custom"
        }
    }
    func size(_ info: CameraInfo?) -> (Int, Int) {
        switch self {
        case .r320: (320, 320)
        case .r480: (480, 480)
        case .r640: (640, 640)
        case .r800: (800, 800)
        case .full, .custom: (info?.maxWidth ?? 1936, info?.maxHeight ?? 1096)
        }
    }
    static func of(_ s: CameraSettings, _ info: CameraInfo?) -> RoiPreset {
        allCases.first { $0 != .custom && $0.size(info) == (s.width, s.height) } ?? .custom
    }
}

/// Settings remembered per target (the last ones recorded with).
struct CapturePreset: Codable, Equatable, Sendable {
    var exposureUs: Int
    var gain: Int
    var width: Int
    var height: Int
    var raw16: Bool
    var limitKind: String
    var limitFrames: Int
    var limitSeconds: Double

    /// Per camera model like CameraSettings ("capturePresets.<vendor>/<model>"; the plain key is from before 9a).
    static let key = "capturePresets"
    /// Starting points for a 0.16″/px colour setup (owner's logs for Saturn); changed by recording.
    static let defaults: [String: CapturePreset] = [
        "Saturn": .init(exposureUs: 20_000, gain: 300, width: 480, height: 480, raw16: false, limitKind: "frames", limitFrames: 5000, limitSeconds: 120),
        "Jupiter": .init(exposureUs: 8000, gain: 275, width: 480, height: 480, raw16: false, limitKind: "seconds", limitFrames: 10000, limitSeconds: 90),
        "Mars": .init(exposureUs: 5000, gain: 250, width: 320, height: 320, raw16: false, limitKind: "seconds", limitFrames: 10000, limitSeconds: 120),
        "Venus": .init(exposureUs: 2000, gain: 150, width: 320, height: 320, raw16: false, limitKind: "frames", limitFrames: 5000, limitSeconds: 60),
        "Mercury": .init(exposureUs: 3000, gain: 200, width: 320, height: 320, raw16: false, limitKind: "frames", limitFrames: 5000, limitSeconds: 60),
        "Uranus": .init(exposureUs: 30_000, gain: 400, width: 320, height: 320, raw16: false, limitKind: "seconds", limitFrames: 5000, limitSeconds: 180),
        "Neptune": .init(exposureUs: 40_000, gain: 420, width: 320, height: 320, raw16: false, limitKind: "seconds", limitFrames: 5000, limitSeconds: 180),
        "Moon": .init(exposureUs: 2000, gain: 100, width: 1936, height: 1096, raw16: false, limitKind: "frames", limitFrames: 2000, limitSeconds: 30),
    ]
    static func storageKey(_ cameraKey: String?) -> String { cameraKey.map { key + "." + $0 } ?? key }
    static func load(for info: CameraInfo? = nil) -> [String: CapturePreset] {
        let ud = UserDefaults.standard
        var data = ud.data(forKey: storageKey(info?.settingsKey))
        if data == nil, let info, info.vendor == .zwo || info.simulated { data = ud.data(forKey: key) }
        guard let d = data, let p = try? JSONDecoder().decode([String: CapturePreset].self, from: d) else { return [:] }
        return p
    }
    static func save(_ p: [String: CapturePreset], for cameraKey: String? = nil) {
        UserDefaults.standard.set(try? JSONEncoder().encode(p), forKey: storageKey(cameraKey))
    }
}
