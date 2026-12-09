import AppKit
import Charts
import SwiftUI

// MARK: - models (derot.service.derotate_api)

struct DerotFrame: Decodable, Identifiable, Hashable, Sendable {
    let tag: String; let time: String; let path: String; let name: String
    let selected: Bool; let why: String; let score: Int; let fit: Double?
    let badge: String; let raw: String?; let conv: String?; let weight: Double
    let rgb: Double?; let rgbTip: String?
    var id: String { tag }
}
struct DerotSystem: Decodable, Hashable, Sendable { let name: String; let label: String }
struct DerotState: Decodable, Sendable {
    let folder: String; let frames: [DerotFrame]; let systems: [DerotSystem]
    let defaultSystem: String?; let spanMin: Double; let minSharpness: Double
    let missing: Int; let inUse: Int; let recApplied: Bool; let status: String
    let referenceFraction: Double?; let windowMin: Double?
}
struct ChartPoint: Decodable, Identifiable, Sendable {
    let tag: String; let min: Double; let score: Double; let alt: Double?
    let `in`: Bool; let label: String; let measured: Bool
    var id: String { tag }
}
struct RecCard: Decodable, Sendable {
    let referenceUtc: String; let referenceLabel: String; let referenceFraction: Double?
    let referenceMin: Double; let windowHalfMin: Double; let included: Int; let total: Int
    let fitMode: String; let moons: Bool; let rings: Bool
    let reasons: [String]; let leftOut: [String]; let warnings: [String]
}
struct SessionAnalysisDTO: Decodable, Sendable {
    let points: [ChartPoint]; let frac0Min: Double; let spanMin: Double; let card: RecCard?
}

// MARK: - store

@MainActor @Observable
final class DerotateStore {
    let service: DerotService
    let camera = StageCamera()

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
    private var globeBalanced: Bool?
    /// Show the map's newest processed version (`<map>_proc*.tif`, saved in the Process tab)
    /// on the stage and the globe; the original when off or when there is none.
    var mapUseProcessed = true
    var mapHasProcessed = false
    /// Saturn's ring map TIFF (to process in the Process tab), nil without rings.
    var mapRingsTif: String?
    private var globeRingsKey: String?
    var mapShown: String?   // the map TIFF on the stage (original or processed)
    var mapPreviews: [String: String] = [:]   // projection -> PNG path
    var mapCoverage: String?
    var mapOutDir: String?
    var mapStatus = "Unrolls every stack in use into one map of the planet."
    /// Venus UV + IR night (its root): "Make map" makes the UV, IR and colour maps.
    var uvirRoot: String?
    var mapKind = "colour"   // colour | UV | IR (Venus UV + IR maps on the stage and the globe)
    private var mapKindPreviews: [String: [String: String]] = [:]
    private var mapKindTifs: [String: String] = [:]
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

    let combine: CombineStore
    var showCombine = false

    init(service: DerotService) {
        self.service = service
        combine = CombineStore(service: service)
    }

    var running: Bool { job?.running ?? false }
    var inUse: Int { frames.filter(\.selected).count }
    var hasBoth: Bool { resultKinds.contains("raw") && resultKinds.contains("preview") }

    private var base: [String: JSONValue] { ["folder": .string(folder ?? "")] }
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
        mapOnStage = nil
        globe.spinning = false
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
        if let p = mapOnStage, p != "globe" { showMap(p) }
        else if !resultKinds.isEmpty { await loadResult() }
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
                    mapOnStage = nil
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

    // MARK: planet map

    static let mapNames = ["cyl": "Cylindrical", "north": "North pole", "south": "South pole", "globe": "Globe",
                           "rings": "Ring map", "rings_plan": "Rings from above"]

    /// The map on the 3D globe (its texture is written beside the map by the service).
    func showGlobe() async {
        guard let tif = mapTif else { return }
        do {
            if globe.info == nil || globe.info?.map != (mapShown ?? tif) || globeBalanced != mapBalance
                || globeRingsKey != mapPreviews["rings"] {
                let i: GlobeInfo = try await service.postJSON(
                    "api/globe/info", ["map": .string(tif), "balance": .bool(mapBalance),
                                       "processed": .bool(mapUseProcessed)])
                let keep = globe.info != nil ? (globe.cm, globe.lat) : nil
                globe.load(i)
                if let keep { globe.cm = keep.0; globe.lat = keep.1 }   // colour or version change: same view
                globeBalanced = mapBalance
                globeRingsKey = mapPreviews["rings"]
                mapShown = i.map
            }
            mapOnStage = "globe"
            shownFrame = nil
            limb = nil
        } catch { self.error = error.localizedDescription }
    }

    func exportGlobe() async {
        guard let tif = mapTif, !running, !globeFormats.isEmpty else { return }
        let j = JobState(title: "Globe animation")
        job = j
        let fmts = ["webp", "mp4", "gif", "apng"].filter { globeFormats.contains($0) }.joined(separator: ",")
        var params: [String: JSONValue] = [
            "map": .string(tif), "processed": .bool(mapUseProcessed),
            "shading": .string(globeShading), "turn": .string(globeTurn),
            "frames": .number(Double(globeFrames)), "fps": .number(globeFps), "size": .number(Double(globeSize)),
            "formats": .string(fmts), "balance": .bool(mapBalance), "margin": .number(globeMargin),
            "webp_quality": globeWebPQuality > 100 ? .string("lossless") : .number(Double(globeWebPQuality))]
        if globe.hasRings { params["rings"] = .bool(globe.showRings) }   // else "auto"
        if globe.info != nil {   // start from the view on the stage
            params["cm"] = .number(globe.cm)
            params["lat"] = .number(globe.lat)
        }
        do {
            try await service.runJob("globe", params: params, into: j)
            if j.finished == "done", let r = j.raw {
                globeFiles = ([r["still"]?.string] + (r["animations"]?.array.map(\.string) ?? [])).compactMap { $0 }
                globeStatus = "Saved \(globeFiles.count) files beside the map: " +
                    globeFiles.map { URL(fileURLWithPath: $0).pathExtension }.joined(separator: ", ")
            } else if j.finished == "error" {
                globeStatus = "Failed: \(j.text)"
            }
            try? await Task.sleep(for: .seconds(2))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func revealGlobe() {
        let urls = globeFiles.map { URL(fileURLWithPath: $0) }
        if !urls.isEmpty { NSWorkspace.shared.activateFileViewerSelecting(urls) }
    }

    func makeMap() async {
        guard folder != nil, !running, !mapProj.isEmpty else { return }
        let j = JobState(title: "Planet map")
        job = j
        let proj = ["cyl", "north", "south"].filter { mapProj.contains($0) }.joined(separator: ",")
        var params = base.merging([
            "system": .string(system), "proj": .string(proj), "res": .number(mapRes),
            "source": .string(mapSource), "grid": .bool(mapGrid), "balance": .bool(mapBalance)]) { $1 }
        if let root = uvirRoot {
            params["folder"] = .string(root)
            params["uvir"] = .bool(true)
            params["system"] = .string("")   // Venus' default: the cloud-top system
        }
        do {
            try await service.runJob("map", params: params, into: j)
            if j.finished == "done", let r = j.raw {
                var prev: [String: String] = [:]
                if case .object(let o)? = r["previews"] { for (k, v) in o { if let s = v.string { prev[k] = s } } }
                mapKindPreviews = ["colour": prev]
                mapKindTifs = [:]
                for flt in ["UV", "IR"] {
                    mapKindPreviews[flt] = (r["filter_maps"]?[flt]?.object ?? [:]).compactMapValues(\.string)
                    if let t = r["filter_tifs"]?[flt]?.string { mapKindTifs[flt] = t }
                }
                mapKind = "colour"
                mapPreviews = prev
                mapCoverage = r["coverage"]?.string
                mapOutDir = r["out_dir"]?.string
                mapTif = r["files"]?.array.compactMap(\.string).first {
                    $0.hasSuffix(".tif") && !$0.hasSuffix("_north.tif") && !$0.hasSuffix("_south.tif") && !$0.contains("_rings") }
                mapShown = mapTif
                mapHasProcessed = false   // a new map has no processed version yet
                mapRingsTif = nil
                await refreshMapVersion()   // ring map (Saturn) and what is processed
                globeFiles = []
                let n = Int(r["frames"]?.double ?? 0)
                let pct = r["covered_pct"]?.double ?? 0
                mapStatus = "\(n) stacks · system \(r["system"]?.string ?? system) · \(pct.formatted(.number.precision(.fractionLength(0...1)))) % of longitudes seen"
                if let u = r["uvir"], let both = u["both_seen_pct"]?.double {
                    mapStatus += " · UV + IR on \(both.formatted(.number.precision(.fractionLength(0...1)))) % of the map"
                }
                if mapTif != nil { mapKindTifs["colour"] = mapTif }
                if let first = ["cyl", "north", "south"].first(where: { prev[$0] != nil }) { showMap(first) }
            } else if j.finished == "error" {
                mapStatus = "Failed: \(j.text)"
            }
            try? await Task.sleep(for: .seconds(2))
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    struct MapVersions: Decodable {
        let map: String; let processed: Bool; let hasProcessed: Bool; let previews: [String: String]; let ringsTif: String?
    }

    /// Original or processed map: its PNGs on the stage, and the globe from the same map.
    /// The Process tab's save count the map version was last read for.
    @ObservationIgnored private var mapVersionGen: Int?

    func refreshMapVersion(processGen: Int) async {
        guard processGen != mapVersionGen else { return }
        mapVersionGen = processGen
        await refreshMapVersion()
    }

    func refreshMapVersion() async {
        guard let tif = mapTif else { return }
        guard let v: MapVersions = try? await service.postJSON(
            "api/map/versions", ["map": .string(tif), "processed": .bool(mapUseProcessed)]) else { return }
        mapHasProcessed = v.hasProcessed
        mapRingsTif = v.ringsTif
        let ringsChanged = v.previews["rings"] != mapPreviews["rings"]   // a processed ring map
        mapPreviews = v.previews
        guard v.map != mapShown || ringsChanged else { return }
        mapShown = v.map
        if let p = mapOnStage {
            if p == "globe" { await showGlobe() } else { showMap(p) }
        }
    }

    /// Open Saturn's ring map in the Process tab (processed like a map; saving remakes the flat
    /// ring maps, and the globe's rings follow).
    func processRings(app: AppModel) {
        guard let tif = mapRingsTif else { return }
        outcomeFolder = URL(fileURLWithPath: tif).deletingLastPathComponent().path
        outcomeImage = tif
        outcomeGen += 1
        app.select(.process)
    }

    /// Open the map in the Process tab (the seen part is processed as the planet).
    func processMap(app: AppModel) {
        guard let tif = mapTif else { return }
        outcomeFolder = URL(fileURLWithPath: tif).deletingLastPathComponent().path
        outcomeImage = tif
        outcomeGen += 1
        app.select(.process)
    }

    func showMap(_ proj: String) {
        if proj == "globe" { Task { await showGlobe() }; return }
        globe.spinning = false
        guard let path = mapPreviews[proj], let img = NSImage(contentsOfFile: path) else { return }
        let rep = img.representations.first
        let size = CGSize(width: rep?.pixelsWide ?? Int(img.size.width), height: rep?.pixelsHigh ?? Int(img.size.height))
        mapOnStage = proj
        colourOnStage = nil
        shownFrame = nil
        limb = nil
        image = img
        imageSize = size
        camera.imageSize = size
        fitRect = CGRect(origin: .zero, size: size)
        camera.show(fitRect)
    }

    /// Venus: show the colour, UV or IR map (stage and globe).
    func setMapKind(_ kind: String) {
        guard let prev = mapKindPreviews[kind], !prev.isEmpty else { return }
        mapKind = kind
        mapPreviews = prev
        mapTif = mapKindTifs[kind]
        mapShown = mapTif
        mapHasProcessed = false
        Task {
            await refreshMapVersion()
            if let p = mapOnStage { if p == "globe" { await showGlobe() } else { showMap(p) } }
        }
    }

    var hasMapKinds: Bool { (mapKindPreviews["UV"]?.isEmpty == false) || (mapKindPreviews["IR"]?.isEmpty == false) }

    /// A colour (UV + IR) PNG on the stage.
    func showColour(_ path: String) {
        guard let img = NSImage(contentsOfFile: path) else { return }
        globe.spinning = false
        let rep = img.representations.first
        let size = CGSize(width: rep?.pixelsWide ?? Int(img.size.width), height: rep?.pixelsHigh ?? Int(img.size.height))
        mapOnStage = nil
        colourOnStage = path
        resultKinds = []
        shownFrame = nil
        limb = nil
        image = img
        imageSize = size
        camera.imageSize = size
        fitRect = CGRect(origin: .zero, size: size)
        // derotation centres the planet: open on it (the frame around it is mostly sky)
        let k = 0.45
        camera.show(CGRect(x: size.width * (1 - k) / 2, y: size.height * (1 - k) / 2,
                           width: size.width * k, height: size.height * k))
    }

    func revealMap() {
        let urls = mapPreviews.values.sorted().map { URL(fileURLWithPath: $0) }
        if !urls.isEmpty { NSWorkspace.shared.activateFileViewerSelecting(urls) }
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

// MARK: - view

struct DerotateView: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showPanel = true
    @State private var showOptions = true

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            DerotateFrameList()
                .navigationSplitViewColumnWidth(min: 290, ideal: 310)
        } detail: {
            VStack(spacing: 0) {
                Group {
                    if store.mapOnStage == "globe" {
                        GlobeStage(model: store.globe)
                    } else {
                        ImageStage(image: store.image, pixelSize: store.imageSize, camera: store.camera, fitRect: store.fitRect) { cam in
                            if let limb = store.limb {
                                LimbLayer(points: limb, camera: cam)
                            }
                        }
                        .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.fitRect).padding(14) }
                    }
                }
                .overlay(alignment: .bottom) {
                    if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
                }
                .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
                .overlay(alignment: .topLeading) {
                    if let c = store.colourOnStage {
                        Text(c.contains("_preview") ? "Colour · preview" : "Colour · raw")
                            .font(Theme.brand(12, .medium))
                            .padding(.horizontal, 12).padding(.vertical, 6)
                            .glassEffect(.regular, in: .capsule)
                            .padding(14)
                    } else if let p = store.mapOnStage {
                        Text("Map · \(store.uvirRoot != nil && store.hasMapKinds ? store.mapKind + " · " : "")\(DerotateStore.mapNames[p] ?? p)")
                            .font(Theme.brand(12, .medium))
                            .padding(.horizontal, 12).padding(.vertical, 6)
                            .glassEffect(.regular, in: .capsule)
                            .padding(14)
                    } else if !store.resultKinds.isEmpty {
                        Text(store.showRaw || !store.resultKinds.contains("preview") ? "Result · raw" : "Result · preview")
                            .font(Theme.brand(12, .medium))
                            .padding(.horizontal, 12).padding(.vertical, 6)
                            .glassEffect(.regular, in: .capsule)
                            .padding(14)
                    }
                }
                if showPanel {
                    SessionPanel()
                        .frame(height: 250)
                }
            }
            .inspector(isPresented: $showOptions) {
                DerotateSidebar().inspectorColumnWidth(min: 320, ideal: 340, max: 460)
            }
        }
        .navigationTitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Derotate")
        .navigationSubtitle(store.folder == nil ? "Derotate" : "\(store.inUse) of \(store.frames.count) frames in use")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { if let f = chooseFolder(prompt: "Open") { Task { await store.open(f) } } } label: {
                    Label("Open measured folder", systemImage: "folder")
                }
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Toggle(isOn: $store.showRaw) { Label("Show raw", systemImage: "square.on.square") }
                    .disabled(!store.hasBoth)
                    .help("Compare the preview (sharpened inputs) with the raw result")
                Toggle(isOn: $store.edges) { Label("RGB edges", systemImage: "camera.filters") }
                    .help("Each colour channel's edges in its own colour: white = aligned, fringes = shift")
                Toggle(isOn: $store.moons) { Label("Moons", systemImage: "moon.stars") }
                    .help("Brighten faint moons in the view; the planet is left as is")
                Toggle(isOn: $showPanel) { Label("Session analysis", systemImage: "chart.xyaxis.line") }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.run("preview") } } label: { Label("Preview", systemImage: "eye") }
                    .buttonStyle(.glassProminent).tint(Theme.astro)
                    .disabled(store.frames.isEmpty || store.running)
                    .keyboardShortcut(.return, modifiers: .command)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showOptions.toggle() } label: { Label("Options", systemImage: "sidebar.trailing") }
            }
        }
        .task(id: store.folder) {
            await app.uvir.refreshIfNeeded(store.folder)
            store.uvirRoot = app.uvir.tagged ? app.uvir.root : nil
        }
        .task {
            // load the previous step's outcome: Measure's folder, again whenever it changed there
            if let f = app.measure.folder, app.measure.outcomeGen != store.handedGen {
                store.handedGen = app.measure.outcomeGen
                await store.open(f)
            }
        }
    }
}

struct LimbLayer: View {
    let points: [[Double]]
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        let pts = points
        Canvas { ctx, _ in
            var p = Path()
            p.addLines(pts.map { t.toView($0[0], $0[1]) })
            p.closeSubpath()
            ctx.stroke(p, with: .color(Theme.astroOnPlate), lineWidth: 1.2)
        }
    }
}

/// Derotation options (right inspector): reference, window, outputs, rolling.
struct DerotateSidebar: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var store = store
        Form {
            Section("Recommended preset") { RecommendationCard() }
            Section("Reference") {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline) {
                        Text("Reference time")
                        Spacer()
                        Text(store.refLabel).font(Theme.brand(13, .medium).monospacedDigit())
                    }
                    SteppedSlider(value: $store.refFraction, range: 0...1, step: 0.001) {
                        Text("Reference time")
                    } onEditingChanged: { editing in
                        if !editing { store.referenceReleased() }
                    }
                    .labelsHidden()
                    .tint(Theme.astro)
                    .disabled(store.frames.isEmpty)
                    HStack {
                        Text(store.frames.first?.time ?? "first frame")
                        Spacer()
                        Text(store.frames.last?.time ?? "last frame")
                    }
                    .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
                .help("The moment the derotated image shows: every stack is rotated to this time. Drag between the first and the last frame of the session.")
                LabeledContent {
                    HStack {
                        TextField("Window", value: $store.windowMin, format: .number.precision(.fractionLength(0...1)))
                            .labelsHidden().frame(width: 60).multilineTextAlignment(.trailing)
                        Stepper("", value: $store.windowMin, in: 0.5...240, step: 1).labelsHidden()
                        Text("min").foregroundStyle(.secondary)
                    }
                } label: {
                    Text("Window")
                    Text("stacks within ±\((store.windowMin / 2).formatted(.number.precision(.fractionLength(0...1)))) min of the reference")
                }
                .help("Total time span of stacks combined into one image, centred on the reference time")
                LabeledContent("Series step") {
                    HStack {
                        TextField("Series step", value: $store.everyMin, format: .number.precision(.fractionLength(0...1)))
                            .labelsHidden().frame(width: 60).multilineTextAlignment(.trailing)
                        Stepper("", value: $store.everyMin, in: 0.5...60, step: 0.5).labelsHidden()
                        Text("min").foregroundStyle(.secondary)
                    }
                }
                Picker("System", selection: $store.system) {
                    ForEach(store.systems, id: \.name) { Text($0.label).tag($0.name) }
                }
                Picker("View", selection: $store.view) {
                    Text("Corrected (unmirrored, axis up)").tag("corrected")
                    Text("As captured").tag("captured")
                }
                Picker("Outputs", selection: $store.outputs) {
                    Text("Raw + preview").tag("both")
                    Text("Raw only (main)").tag("raw")
                    Text("Preview only (_conv)").tag("preview")
                }
                .help("Raw: derotated unsharpened stacks, for your final processing.\nPreview: the same derotation of the sharpened _conv stacks, to judge it right away.")
                HStack {
                    Button("Preview") { Task { await store.run("preview") } }
                    Button("Save image") { Task { await store.run("save") } }
                    Button("Save series") { Task { await store.run("series") } }
                }
                .buttonStyle(.glass)
                .disabled(store.frames.isEmpty || store.running)
                Text(store.status).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            Section("Rolling") {
                Stepper("Batch \(store.batchSize) frames", value: $store.batchSize, in: 2...60)
                    .help("Rolling: each image from N consecutive frames (1-N, 2-N+1, ...)")
                Stepper("Step \(store.batchStep)", value: $store.batchStep, in: 1...30)
                Button { Task { await store.run("rolling") } } label: {
                    Label("Save rolling", systemImage: "film.stack").frame(maxWidth: .infinity)
                }
                .buttonStyle(.glass)
                .disabled(store.frames.isEmpty || store.running)
                .help("Derotate every batch of consecutive selected frames, for an animation")
                Text("Derotated images only, no processing: raw stacks → rolling-N\(store.batchSize)\(store.batchStep > 1 ? "-s\(store.batchStep)" : "")/raw, _conv stacks → …/conv. Process one folder, then make the animation in the Process tab.")
                    .font(.caption).foregroundStyle(.secondary)
                ForEach(store.rollingDirs, id: \.self) { d in
                    HStack {
                        Label(URL(fileURLWithPath: d).lastPathComponent, systemImage: "folder").font(.callout)
                        Spacer()
                        Button("Process & animate") {
                            store.outcomeFolder = d; store.outcomeImage = nil; store.outcomeGen += 1
                            app.select(.process)   // Process loads this outcome when it appears
                        }
                        .buttonStyle(.borderless)
                        .help("Open this folder in the Process tab: Apply to folder, then Animation")
                    }
                }
                if !store.rollingDirs.isEmpty {
                    Button("Reveal in Finder", systemImage: "folder") { store.revealRolling() }
                }
            }
            if app.uvir.venus { ColourSection() }
            MapSection()
        }
        .formStyle(.grouped)
    }
}

/// The session's frames (left, full height): thumbnail, tick, time, score, fit, RGB shift, stacks.
/// Click a row to preview that frame; the tick decides whether it is stacked.
struct DerotateFrameList: View {
    @Environment(DerotateStore.self) private var store
    @State private var selectedRow: String?

    var body: some View {
        List(selection: Binding(get: { selectedRow }, set: { tag in
            selectedRow = tag
            if let f = store.frames.first(where: { $0.tag == tag }) { Task { await store.previewFrame(f) } }
        })) {
            Section {
                ForEach(store.frames) { f in DerotFrameRow(f: f).tag(f.tag) }
            } header: {
                HStack(spacing: 6) {
                    Text(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Frames")
                    Spacer()
                    Text("Score").frame(width: 34, alignment: .trailing)
                    Text("Fit").frame(width: 36, alignment: .trailing)
                    Text("RGB").frame(width: 28, alignment: .trailing)
                    Color.clear.frame(width: 16)
                }
            }
        }
        .overlay {
            if store.frames.isEmpty {
                ContentUnavailableView {
                    Label("No frames", systemImage: "rotate.3d")
                } description: {
                    Text("Open a measured folder to derotate it.")
                } actions: {
                    Button("Open folder…") { if let f = chooseFolder(prompt: "Open") { Task { await store.open(f) } } }
                        .buttonStyle(.glassProminent)
                }
            }
        }
        .safeAreaInset(edge: .bottom) {
            HStack {
                Button("Auto select") { Task { await store.autoSelect() } }
                    .help("Forget your ticks: leave out flagged and soft frames automatically")
                Spacer()
                Text("min score").foregroundStyle(.secondary)
                TextField("min", value: Binding(get: { store.minSharpness }, set: { v in Task { await store.setMinSharpness(min(max(v, 0), 1)) } }),
                          format: .number.precision(.fractionLength(2)))
                    .labelsHidden().frame(width: 48).multilineTextAlignment(.trailing)
                Stepper("", value: Binding(get: { store.minSharpness }, set: { v in Task { await store.setMinSharpness(min(max(v, 0), 1)) } }), in: 0...1, step: 0.05)
                    .labelsHidden()
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .disabled(store.frames.isEmpty)
        }
    }
}

struct DerotFrameRow: View {
    @Environment(DerotateStore.self) private var store
    let f: DerotFrame

    var body: some View {
        HStack(spacing: 6) {
            Toggle("", isOn: Binding(get: { f.selected }, set: { _ in Task { await store.toggle(f.tag) } }))
                .labelsHidden().toggleStyle(.checkbox)
                .help(f.why.isEmpty ? "used" : f.why)
            Thumbnail(path: f.conv ?? f.path, service: store.service, size: 34)
                .opacity(f.selected ? 1 : 0.45)
            Text(f.time).font(Theme.brand(13, .medium).monospacedDigit())
                .foregroundStyle(f.selected ? .primary : .secondary)
                .lineLimit(1).fixedSize()
            Spacer(minLength: 4)
            Text("\(f.score)").monospacedDigit().foregroundStyle(f.selected ? .primary : .secondary)
                .frame(width: 34, alignment: .trailing).help("Score")
            Text(f.fit.map { String(format: "%.2f", $0) } ?? "—").monospacedDigit().foregroundStyle(.secondary)
                .frame(width: 36, alignment: .trailing).help("Fit quality")
            Text(f.rgb.map { String(format: "%.1f", $0) } ?? "—").monospacedDigit().foregroundStyle(.secondary)
                .frame(width: 28, alignment: .trailing).help(f.rgbTip ?? "RGB shift |B−R| (px)")
            Image(systemName: f.raw != nil && f.conv != nil ? "square.on.square" : "square")
                .font(.caption).foregroundStyle(.secondary).frame(width: 16)
                .help([f.raw.map { "raw: " + URL(fileURLWithPath: $0).lastPathComponent },
                       f.conv.map { "conv: " + URL(fileURLWithPath: $0).lastPathComponent }].compactMap { $0 }.joined(separator: "\n"))
        }
        .padding(.vertical, 2)
        .help(f.name + (f.why.isEmpty ? "" : " — \(f.why)") + "\nClick to preview")
    }
}

/// Score chart (stacks in/out, window, reference, altitude); the recommendation is in the options.
struct SessionPanel: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        SessionChartView()
            .frame(minWidth: 200)
            .padding(12)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 14))
            .padding(12)
    }
}

struct SessionChartView: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        if let a = store.analysis, !a.points.isEmpty {
            let alts = a.points.compactMap(\.alt)
            let altMax = max(alts.max() ?? 90, 1)
            Chart {
                if let ref = store.refMinutes {
                    let half = store.windowMin / 2
                    RectangleMark(xStart: .value("from", ref - half), xEnd: .value("to", ref + half), yStart: .value("lo", 0), yEnd: .value("hi", 105))
                        .foregroundStyle(Theme.astro.opacity(0.12))
                    RuleMark(x: .value("Reference", ref))
                        .foregroundStyle(Theme.astro)
                        .lineStyle(StrokeStyle(lineWidth: 1.5))
                }
                if let rec = a.card {
                    RuleMark(x: .value("Recommended", rec.referenceMin))
                        .foregroundStyle(Theme.run.opacity(0.9))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                        .annotation(position: .top, alignment: .leading) {
                            Text("rec \(rec.referenceLabel)").font(.caption2).foregroundStyle(Theme.run)
                        }
                }
                ForEach(a.points.filter { $0.alt != nil }) { p in
                    LineMark(x: .value("min", p.min), y: .value("Altitude", p.alt! / altMax * 100), series: .value("s", "alt"))
                        .foregroundStyle(.secondary.opacity(0.6))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [2, 2]))
                }
                ForEach(a.points) { p in
                    PointMark(x: .value("min", p.min), y: .value("Score", p.score))
                        .symbol(p.in ? .circle : .circle)
                        .symbolSize(p.in ? 60 : 40)
                        .foregroundStyle(p.in ? Theme.astro : Color.secondary.opacity(0.5))
                        .opacity(p.measured ? 1 : 0.4)
                }
            }
            .chartYScale(domain: 0...105)
            .chartYAxis {
                AxisMarks(position: .leading, values: [0, 25, 50, 75, 100]) { v in
                    AxisGridLine(); AxisValueLabel { Text("\(v.as(Int.self) ?? 0)") }
                }
                AxisMarks(position: .trailing, values: [0, 50, 100]) { v in
                    AxisValueLabel { Text(String(format: "%.0f°", Double(v.as(Int.self) ?? 0) / 100 * altMax)).foregroundStyle(.secondary) }
                }
            }
            .chartXAxisLabel("minutes")
            .chartYAxisLabel("score", position: .leading)
            .chartYAxisLabel("altitude", position: .trailing)
            .chartOverlay { proxy in
                GeometryReader { geo in
                    Rectangle().fill(.clear).contentShape(Rectangle())
                        .onTapGesture { loc in
                            guard let plot = proxy.plotFrame else { return }
                            let x = loc.x - geo[plot].origin.x
                            guard let m: Double = proxy.value(atX: x) else { return }
                            if let p = a.points.min(by: { abs($0.min - m) < abs($1.min - m) }) {
                                Task { await store.toggle(p.tag) }
                            }
                        }
                }
            }
            .help("Click a stack to put it in or out")
        } else {
            ContentUnavailableView(store.analysisNote, systemImage: "chart.dots.scatter")
        }
    }
}

struct RecommendationCard: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        @Bindable var store = store
        VStack(alignment: .leading, spacing: 8) {
            Group {
                VStack(alignment: .leading, spacing: 4) {
                    if let c = store.analysis?.card {
                        Text(LocalizedStringKey("**\(c.referenceLabel) UT** · window ±\(c.windowHalfMin.formatted()) min · \(c.included) of \(c.total) stacks · limb fit \(c.fitMode)"
                             + (c.moons ? " · moons on" : "") + (c.rings ? " · rings on" : "")))
                            .font(.callout)
                        ForEach(c.reasons + c.leftOut, id: \.self) { r in Text("• " + r).font(.caption) }
                        ForEach(c.warnings, id: \.self) { w in Text("• " + w).font(.caption).foregroundStyle(Theme.run) }
                    } else {
                        Text(store.analysing ? "Analysing the session…" : "Recommended preset: open a session.")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Button("Apply") { Task { await store.applyRecommended(save: true) } }
                    .help("Use the recommended stacks, weights, reference and window")
                Button("Edit") { Task { await store.applyRecommended(save: false) } }
                    .help("Load the recommendation into the controls to adjust it")
                Button("Derotate now") { Task { await store.derotateRecommended() } }
                    .buttonStyle(.glassProminent).tint(Theme.astro)
            }
            .buttonStyle(.glass)
            .disabled(store.analysis?.card == nil || store.frames.isEmpty || store.running)
            Picker("Rate result", selection: Binding(get: { store.rating }, set: { n in store.rating = n; if n > 0 { Task { await store.rate(n) } } })) {
                Text("Rate result…").tag(0)
                Text("1 poor").tag(1); Text("2").tag(2); Text("3").tag(3); Text("4").tag(4); Text("5 excellent").tag(5)
            }
            .labelsHidden()
            .disabled(!store.canRate)
        }
    }
}

/// Planet map of the whole night: projections, resolution, source; the result on the stage.
struct MapSection: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app

    private func projBinding(_ p: String) -> Binding<Bool> {
        Binding(get: { store.mapProj.contains(p) },
                set: { on in if on { store.mapProj.insert(p) } else { store.mapProj.remove(p) } })
    }

    var body: some View {
        @Bindable var store = store
        Section("Map") {
            HStack {
                ForEach(["cyl", "north", "south"], id: \.self) { p in
                    Toggle(DerotateStore.mapNames[p] ?? p, isOn: projBinding(p)).toggleStyle(.checkbox)
                }
            }
            .help("Cylindrical: latitude against longitude, the whole night unrolled. Polar: each pole seen from above, out to the equator.")
            Picker("Resolution", selection: $store.mapRes) {
                Text("0.5° (fast)").tag(0.5)
                Text("0.25°").tag(0.25)
                Text("0.1° (large)").tag(0.1)
            }
            Picker("From", selection: $store.mapSource) {
                Text("Sharpened stacks (_conv)").tag("conv")
                Text("Raw stacks").tag("raw")
            }
            .help("Raw stacks give a map for your own processing; sharpened ones show detail right away")
            Toggle("Grid on the PNG", isOn: $store.mapGrid)
            Toggle("Neutral colour", isOn: $store.mapBalance)
                .help("Balance the map pictures and the globe so the planet's average colour is neutral (stacks are often blue or red). The 16-bit TIFF keeps the stacks' own colour for processing.")
                .onChange(of: store.mapBalance) { if store.mapOnStage == "globe" { Task { await store.showGlobe() } } }
            Button { Task { await store.makeMap() } } label: {
                Label("Make map", systemImage: "globe.americas").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .disabled(store.frames.isEmpty || store.running || store.mapProj.isEmpty)
            .help("Every stack in use, in the system above, into <folder>/maps: 16-bit TIFF + PNG per projection, a coverage strip and a log")
            Button { store.showCombine = true } label: {
                Label("Combine nights…", systemImage: "square.stack.3d.down.right").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .disabled(store.running)
            .help("One map from several nights: finds your nights, suggests the shortest run that sees every longitude, builds a session folder of links and maps it")
            if store.uvirRoot != nil {
                Text("Venus UV + IR: makes the UV map, the IR map and the colour map mixed from them.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if store.hasMapKinds {
                Picker("Map of", selection: Binding(get: { store.mapKind }, set: { store.setMapKind($0) })) {
                    Text("Colour").tag("colour"); Text("UV").tag("UV"); Text("IR").tag("IR")
                }
                .pickerStyle(.segmented)
                .help("The colour map (R = IR, G = ½ IR + ½ UV, B = UV, brightness = UV) or one filter's own map")
            }
            if !store.mapPreviews.isEmpty {
                Picker("Show", selection: Binding(get: { store.mapOnStage ?? "" }, set: { store.showMap($0) })) {
                    ForEach(["cyl", "north", "south", "rings", "rings_plan"].filter { store.mapPreviews[$0] != nil } + (store.mapTif != nil ? ["globe"] : []), id: \.self) {
                        Text(DerotateStore.mapNames[$0] ?? $0).tag($0)
                    }
                }
                .pickerStyle(.segmented)
                if let c = store.mapCoverage, let img = NSImage(contentsOfFile: c) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Longitudes each stack added").font(.caption).foregroundStyle(.secondary)
                        Image(nsImage: img).resizable().interpolation(.none).frame(height: 60)
                            .clipShape(.rect(cornerRadius: 4))
                    }
                }
                Button { store.processMap(app: app) } label: {
                    Label("Process map…", systemImage: "slider.horizontal.3").frame(maxWidth: .infinity)
                }
                .help("Open the map in the Process tab: sharpening, colour and levels on the seen part, across longitude 0/360 without a seam. Saving remakes the polar views; the globe then uses it.")
                if store.mapRingsTif != nil {
                    Button { store.processRings(app: app) } label: {
                        Label("Process rings…", systemImage: "circle.circle").frame(maxWidth: .infinity)
                    }
                    .help("Open Saturn's ring map in the Process tab: sharpening, colour and levels around the rings without a seam. Saving remakes the ring map pictures; the globe's rings then use it (at the original rings' brightness).")
                }
                if store.mapHasProcessed {
                    Toggle("Processed map", isOn: $store.mapUseProcessed)
                        .help("Show the newest map and ring map saved in the Process tab (their own colour and levels) on the stage, the globe and its animations. Off: as made.")
                        .onChange(of: store.mapUseProcessed) { Task { await store.refreshMapVersion() } }
                }
                Button { Task { await store.copySessions() } } label: {
                    Label("Copy sessions table", systemImage: "tablecells").frame(maxWidth: .infinity)
                }
                .help("The nights in this map (date, stacks, UT, longitudes, photo links from Settings → Site) on the clipboard as a table: paste it into a forum post or a document. Also saved beside the map.")
                Button("Reveal in Finder", systemImage: "folder") { store.revealMap() }
            }
            Text(store.mapStatus).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        }
        // a map processed in the Process tab meanwhile (only then: the tab is kept between switches)
        .task(id: app.process.savedGen) { await store.refreshMapVersion(processGen: app.process.savedGen) }
        .sheet(isPresented: $store.showCombine) { CombineSheet().environment(store) }
        if store.mapTif != nil { GlobeSection() }
    }
}


/// Turn-around animation of the globe (rendered by the service, same as `derot globe`).
struct GlobeSection: View {
    @Environment(DerotateStore.self) private var store

    private func fmt(_ f: String) -> Binding<Bool> {
        Binding(get: { store.globeFormats.contains(f) },
                set: { on in if on { store.globeFormats.insert(f) } else { store.globeFormats.remove(f) } })
    }

    var body: some View {
        @Bindable var store = store
        Section("Globe animation") {
            Picker("Turn", selection: $store.globeTurn) {
                Text("Swing over the seen part").tag("seen")
                Text("Full rotation").tag("full")
            }
            .help("A short night saw only part of the planet: the swing keeps the seen part in front, a full turn shows the unseen side in grey")
            Picker("Shading", selection: $store.globeShading) {
                Text("Limb darkening (like a photo)").tag("limb")
                Text("Flat (like the map)").tag("flat")
                Text("Phase (the night's sunlight)").tag("phase")
            }
            Stepper("\(store.globeFrames) frames", value: $store.globeFrames, in: 12...360, step: 12)
            LabeledContent("Frame rate") {
                HStack {
                    TextField("fps", value: $store.globeFps, format: .number.precision(.fractionLength(0...1)))
                        .labelsHidden().frame(width: 50).multilineTextAlignment(.trailing)
                    Text("fps").foregroundStyle(.secondary)
                }
            }
            Picker("Size", selection: $store.globeSize) {
                Text("400 px").tag(400); Text("600 px").tag(600); Text("900 px").tag(900)
            }
            Picker("Space around", selection: $store.globeMargin) {
                Text("Tight").tag(0.04); Text("Normal").tag(0.12); Text("Wide").tag(0.2)
            }
            .help("Empty space around the planet (or Saturn's rings) on each side of the exported picture")
            HStack {
                ForEach(["webp", "mp4", "gif", "apng"], id: \.self) { f in
                    Toggle(f.uppercased(), isOn: fmt(f)).toggleStyle(.checkbox)
                }
            }
            .help("APNG is lossless, GIF has 256 colours, MP4 plays everywhere")
            if store.globeFormats.contains("webp") {
                Picker("WebP quality", selection: $store.globeWebPQuality) {
                    Text("Lossless").tag(101)
                    Text("95").tag(95); Text("90").tag(90); Text("80").tag(80)
                }
                .help("90 is about 10x smaller than lossless with no visible change; 80 softens fine detail")
            }
            Button { Task { await store.exportGlobe() } } label: {
                Label("Export turn animation", systemImage: "film").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .disabled(store.running || store.globeFormats.isEmpty)
            .help("Starts from the view on the stage (turn it with the Globe view), saved beside the map")
            if !store.globeFiles.isEmpty {
                Button("Reveal in Finder", systemImage: "folder") { store.revealGlobe() }
            }
            Text(store.globeStatus).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        }
    }
}
