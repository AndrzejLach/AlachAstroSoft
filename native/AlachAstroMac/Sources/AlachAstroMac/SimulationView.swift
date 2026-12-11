import AppKit
import SwiftUI

// MARK: - service DTOs (docs/design/simulation.md, service/simulate_api.py)

struct SimFile: Decodable, Identifiable, Hashable {
    let path: String
    let name: String
    let measured: Bool
    let reason: String?
    var id: String { path }
}

struct SimMap: Decodable, Hashable {
    let path: String
    let kind: String
    let gapDays: Double?
    let system: String
    let processed: String?
    let ringMap: Bool
    enum CodingKeys: String, CodingKey {
        case path, kind, system, processed
        case gapDays = "gap_days", ringMap = "ring_map"
    }
}

struct SimAuto: Decodable, Hashable {
    let path: String?
    let kind: String
    let reason: String
}

/// A public reference map of the catalogue (downloaded only on request) or one the user added.
struct SimRefMap: Decodable, Hashable {
    let id: String
    let title: String
    let source: String
    let credit: String
    let licence: String
    let size: Int?
    let available: Bool
    let reason: String
    let installed: Bool
    let ok: Bool
}

struct SimSources: Decodable {
    let image: String
    let measured: Bool
    let error: String?
    let planet: String?
    let time: String?
    let maps: [SimMap]
    let auto: SimAuto?
    let ringMap: Bool
    let measurement: JSONValue?
    let refmaps: [SimRefMap]?
    enum CodingKeys: String, CodingKey {
        case image, measured, error, planet, time, maps, auto, measurement, refmaps
        case ringMap = "ring_map"
    }
}

struct SimMoonMark: Decodable, Hashable {
    let name: String
    let x: Double
    let y: Double
    let r: Double
    let front: Bool?
}

struct SimOutlines: Decodable {
    let limb: [[[Double]]]
    let terminator: [[[Double]]]
    let graticule: [[[Double]]]
    let cm: [[[Double]]]
    let lon0: [[[Double]]]?
    let ringEdges: [[[Double]]]
    let ringShadow: [[[Double]]]
    let moons: [SimMoonMark]
    let shadows: [SimMoonMark]
    enum CodingKeys: String, CodingKey {
        case limb, terminator, graticule, cm, lon0, moons, shadows
        case ringEdges = "ring_edges", ringShadow = "ring_shadow"
    }
}

struct SimReply: Decodable {
    let cacheKey: String
    let image: String
    let imagePng: String
    let simPng: String
    let width: Int
    let height: Int
    let outlines: SimOutlines
    let facts: [String: JSONValue]
    let match: Double?
    let warnings: [String]
    let cached: Bool
    enum CodingKeys: String, CodingKey {
        case image, width, height, outlines, facts, match, warnings, cached
        case cacheKey = "cache_key", imagePng = "image_png", simPng = "sim_png"
    }
}

/// One shown simulation: the reply and its two pictures (decoded once).
struct SimShown {
    let reply: SimReply
    let image: NSImage
    let sim: NSImage
}

// MARK: - store

@MainActor @Observable
final class SimulationStore {
    let service: DerotService
    let camera = StageCamera()

    var folder: String?
    var files: [SimFile] = []
    var path: String?
    var sources: SimSources?
    var shown: SimShown?
    var matches: [String: Double] = [:]
    var rendering = false
    var error: String?
    var status = "Open a folder of measured images (or finish a step before this tab)."
    var saving = false

    // options (SimOptions); every change re-renders after a short pause
    var texture = "auto" { didSet { changed() } }          // auto | none | a map path
    var processedMap = false { didSet { changed() } }
    var lonOffset = 0.0 { didSet { changed() } }
    var colour = "auto" { didSet { changed() } }           // auto | map | image
    /// Simulation px per image px: 1, or 2 / 4 when zoomed in (set from the zoom).
    var renderScale = 1 { didSet { if renderScale != oldValue { changed() } } }
    var fittingOffset = false
    var offsetNote: String?
    var shading = "phase" { didSet { changed() } }         // phase | limb | flat
    var ldMode = "fit" { didSet { changed() } }            // fit | map | fixed
    var ldK = 0.75 { didSet { if ldMode == "fixed" { changed() } } }
    var rings = "auto" { didSet { changed() } }            // auto | map | nominal | off
    var moons = true { didSet { changed() } }
    var moonShadows = true { didSet { changed() } }
    var matchLevels = true { didSet { changed() } }
    var matchBlur = true { didSet { changed() } }
    var showOutlines = false

    // compare modes (no service call: they only change what is drawn)
    var mode = "side"                 // side | blink | swipe | overlay
    var swapped = false               // side by side: simulation on the left
    var blinkSecs = 0.8               // blink: seconds per picture
    var blinkSim = false              // blink: the simulation is up
    var holdSim = false               // Space held: the simulation is up
    var divider: Double?              // swipe: image px (x, or y when horizontal); nil = the planet's centre
    var dividerHorizontal = false
    var blend = 0.0                   // overlay: simulation opacity 0-1
    var layers: Set<String> = ["limb", "terminator", "grid", "lon0", "rings", "moons"]
    var outlinesOn = "image"          // which pictures get the outlines: image | simulation | both
    var saveOutlinesOn = "none"       // the same for saved side / swipe / blink pictures (+ none)
    var outlinesExpanded = true
    var saveKinds: Set<String> = ["side", "overlay", "swipe", "blink"]

    /// The divider in image px: the user's, else through the planet's centre.
    var dividerAt: Double {
        if let d = divider { return d }
        guard let r = fitRect else { return Double(dividerHorizontal ? camera.imageSize.height : camera.imageSize.width) / 2 }
        return Double(dividerHorizontal ? r.midY : r.midX)
    }

    func moveDivider(by d: Double) {
        let top = Double(dividerHorizontal ? camera.imageSize.height : camera.imageSize.width)
        divider = min(max(dividerAt + d, 0), max(top, 1))
    }
    var gridDeg = 15.0 { didSet { changed() } }

    /// Which outcome of the earlier steps this tab opened last (loads run once).
    @ObservationIgnored var processGen = -1
    @ObservationIgnored var derotateGen = -1
    @ObservationIgnored var measureGen = -1
    /// Service requests sent (the self-test checks a revisit sends none).
    @ObservationIgnored var requests = 0

    @ObservationIgnored private var cache: [String: SimShown] = [:]
    @ObservationIgnored private var debounce: Task<Void, Never>?
    @ObservationIgnored private var inFlight = false
    @ObservationIgnored private var again = false
    @ObservationIgnored private var restoring = false

    init(service: DerotService) { self.service = service }

    var isSaturn: Bool { sources?.planet == "saturn" }

    var fitRect: CGRect? {
        guard case .object(let m)? = sources?.measurement,
              case .number(let cx)? = m["center_x"], case .number(let cy)? = m["center_y"],
              case .number(let r)? = m["eq_radius_px"] else { return nil }
        let rr = isSaturn ? r * 2.35 : r * 1.05   // Saturn: the rings
        return CGRect(x: cx - rr, y: cy - rr, width: 2 * rr, height: 2 * rr)
    }

    /// The body sent with every render (SimOptions fields).
    var options: [String: JSONValue] {
        var o: [String: JSONValue] = [
            "texture": .string(texture), "processed_map": .bool(processedMap),
            "lon_offset_deg": .number(lonOffset), "shading": .string(shading),
            "rings": .string(rings), "moons": .bool(moons), "moon_shadows": .bool(moonShadows),
            "match_levels": .bool(matchLevels), "blur": matchBlur ? .string("match") : .number(0),
            "grid_deg": .number(gridDeg), "colour": .string(colour), "scale": .number(Double(renderScale)),
        ]
        o["ld_k"] = ldMode == "fixed" ? .number(ldK) : .string(ldMode)
        return o
    }

    private func cacheKey(_ p: String) -> String {
        let enc = JSONEncoder()
        enc.outputFormatting = .sortedKeys   // the same options always give the same key
        let data = (try? enc.encode(JSONValue.object(options))) ?? Data()
        return p + "|" + (String(data: data, encoding: .utf8) ?? "")
    }

    // MARK: loading

    func openFolder(_ d: String, select: String? = nil) async {
        struct F: Decodable { let folder: String; let files: [SimFile] }
        do {
            requests += 1
            let f: F = try await service.getJSON("api/simulate/files", ["folder": d], snake: false)
            folder = f.folder
            files = f.files
            error = nil
            let pick = files.first { $0.path == select } ?? files.first { $0.measured } ?? files.first
            if let p = pick?.path { await open(p) }
            else { status = "No images in \(URL(fileURLWithPath: d).lastPathComponent)." }
        } catch { self.error = error.localizedDescription }
    }

    func open(_ p: String) async {
        guard p != path || shown == nil else { return }
        path = p
        shown = nil
        do {
            requests += 1
            let s: SimSources = try await service.getJSON("api/simulate/sources", ["image": p], snake: false)
            guard path == p else { return }
            sources = s
            restoring = true
            if texture != "auto", texture != "none", !s.maps.contains(where: { $0.path == texture }) { texture = "auto" }
            if !isSaturn { rings = "auto" }
            restoring = false
            if !s.measured {
                status = s.error ?? "Not measured."
                return
            }
            await render()
        } catch { self.error = error.localizedDescription }
    }

    /// Download a catalogue reference map (a service job), then look at the image's maps again.
    var fetching: String?
    func fetchRefMap(_ id: String) async {
        guard fetching == nil, let p = path else { return }
        fetching = "Starting…"
        defer { fetching = nil }
        let job = JobState(title: "Reference map")
        do {
            requests += 1
            try await service.runJob("refmaps-fetch", params: ["id": .string(id)], into: job) { [weak self] ev in
                if let t = ev.text { self?.fetching = t }
            }
            if job.finished != "done" { self.error = job.text; return }
            cache.removeAll()
            shown = nil
            await open(p)
        } catch { self.error = error.localizedDescription }
    }

    private func changed() {
        guard !restoring, path != nil else { return }
        debounce?.cancel()
        debounce = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(250))
            guard !Task.isCancelled else { return }
            await self?.render()
        }
    }

    /// One request in flight; a change meanwhile renders again afterwards (the newest wins).
    func render() async {
        guard let p = path, sources?.measured == true else { return }
        let key = cacheKey(p)
        if let c = cache[key] { show(c, for: p); return }
        if inFlight { again = true; return }
        inFlight = true
        rendering = true
        defer { inFlight = false; rendering = false }
        do {
            var body = options
            body["image"] = .string(p)
            requests += 1
            let r: SimReply = try await service.postJSON("api/simulate", body, snake: false)
            debug("simulate: reply \(r.cacheKey) cached \(r.cached)")
            if let img = NSImage(contentsOfFile: r.imagePng), let sim = NSImage(contentsOfFile: r.simPng) {
                let s = SimShown(reply: r, image: img, sim: sim)
                cache[key] = s
                if cache.count > 64 { cache.removeAll() }   // a session's worth; the service keeps the rest on disk
                if path == p && cacheKey(p) == key { show(s, for: p) }
                else { debug("simulate: reply for \(p) not shown (now \(path ?? "-"))") }
                error = nil
            } else {
                error = "The simulation pictures could not be read (\(r.simPng))."
            }
        } catch {
            if ProcessInfo.processInfo.environment["DEROT_DEBUG"] != nil {
                FileHandle.standardError.write(Data("simulate: \(error)\n".utf8))
            }
            if path == p { self.error = error.localizedDescription }
        }
        if again { again = false; await render() }
    }

    private func show(_ s: SimShown, for p: String) {
        let first = shown == nil || camera.imageSize != CGSize(width: s.reply.width, height: s.reply.height)
        shown = s
        if let m = s.reply.match { matches[p] = m }
        camera.imageSize = CGSize(width: s.reply.width, height: s.reply.height)
        if first { camera.show(fitRect) }
        status = statusLine(s.reply)
    }

    private func statusLine(_ r: SimReply) -> String {
        var parts: [String] = []
        if let m = r.match { parts.append(String(format: "match %.3f", m)) }
        parts.append(texName(r.facts["texture"]?.string))
        if r.cached { parts.append("cached") }
        return parts.joined(separator: " · ")
    }

    func texName(_ p: String?) -> String {
        p.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "no map (plain disc)"
    }

    private func debug(_ t: String) {
        if ProcessInfo.processInfo.environment["DEROT_DEBUG"] != nil { FileHandle.standardError.write(Data((t + "\n").utf8)) }
    }

    /// Zoomed in past 1.5x / 3x: render the simulation 2x / 4x finer (at most ~16 M rays).
    func zoomChanged(_ zoom: CGFloat) {
        let w = Double(camera.imageSize.width), h = Double(camera.imageSize.height)
        var s = zoom >= 3 ? 4 : zoom >= 1.5 ? 2 : 1
        while s > 1 && w * h * Double(s * s) > 16e6 { s /= 2 }
        debug("simulate: zoom \(zoom) -> scale \(s) (\(w) x \(h))")
        renderScale = s
    }

    /// Turn the map to the longitude that matches the image best (service, a few seconds).
    func fitOffset() async {
        guard let p = path, !fittingOffset else { return }
        struct R: Decodable { let offset: Double; let score: Double; let scoreAtZero: Double; let flat: Bool
            enum CodingKeys: String, CodingKey { case offset, score, flat, scoreAtZero = "score_at_zero" } }
        fittingOffset = true
        offsetNote = nil
        defer { fittingOffset = false }
        do {
            var body = options
            body["image"] = .string(p)
            requests += 1
            let r: R = try await service.postJSON("api/simulate/fit-offset", body, snake: false)
            lonOffset = (r.offset * 2).rounded() / 2
            offsetNote = r.flat
                ? "The map has hardly any longitude features: the fit is a guess."
                : String(format: "Best match %+.1f° (match %.3f, at 0°: %.3f)", r.offset, r.score, r.scoreAtZero)
        } catch { self.error = error.localizedDescription }
    }

    // MARK: output

    /// The CLI's pictures for this image in `<folder>/simulated/`.
    func save() async {
        guard let p = path, !saving else { return }
        saving = true
        defer { saving = false }
        struct S: Decodable { let outDir: String; let files: [String]
            enum CodingKeys: String, CodingKey { case outDir = "out_dir", files } }
        do {
            var body = options
            body["image"] = .string(p)
            let order = ["side", "overlay", "swipe", "blink"]
            body["compare"] = .array(order.filter(saveKinds.contains).map { .string($0) })
            body["scale"] = .number(1)
            body["outlines_on"] = .string(saveOutlinesOn)
            let layerOrder = ["limb", "terminator", "grid", "cm", "lon0", "rings", "moons"]
            body["layers"] = .array(layerOrder.filter(layers.contains).map { .string($0) })
            requests += 1
            let s: S = try await service.postJSON("api/simulate/save", body, snake: false)
            status = "Saved \(s.files.count) files in \(URL(fileURLWithPath: s.outDir).lastPathComponent)/"
        } catch { self.error = error.localizedDescription }
    }
}

// MARK: - view

struct SimulationView: View {
    @Environment(SimulationStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    var body: some View {
        NavigationSplitView {
            List(selection: Binding(get: { store.path }, set: { p in if let p, p != store.path { Task { await store.open(p) } } })) {
                Section(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Images") {
                    ForEach(store.files) { f in
                        HStack {
                            Label(f.name, systemImage: f.measured ? "photo" : "questionmark.circle").lineLimit(1)
                            Spacer()
                            if let m = store.matches[f.path] {
                                Text(String(format: "%.3f", m)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                            }
                        }
                        .help(f.measured ? f.name : (f.reason ?? "not measured"))
                        .tag(f.path)
                    }
                }
            }
            .overlay {
                if store.files.isEmpty {
                    ContentUnavailableView {
                        Label("No images", systemImage: "square.split.2x1")
                    } description: {
                        Text("Open a folder of measured images. The last result of Measure, Derotate or Process opens here by itself.")
                    } actions: {
                        Button("Open folder…") { if let d = chooseFolder() { Task { await store.openFolder(d) } } }
                            .buttonStyle(.glassProminent)
                    }
                }
            }
            .navigationSplitViewColumnWidth(min: 220, ideal: 270)
        } detail: {
            SimStage()
                .inspector(isPresented: $showInspector) {
                    SimInspector().inspectorColumnWidth(min: 300, ideal: 340, max: 460)
                }
        }
        .navigationTitle(store.path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Simulation")
        .navigationSubtitle(store.sources?.time.map { String($0.prefix(19)).replacingOccurrences(of: "T", with: " ") + " UT" } ?? "")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { if let d = chooseFolder() { Task { await store.openFolder(d) } } } label: { Label("Open folder", systemImage: "folder") }
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                @Bindable var store = store
                Picker("Compare", selection: $store.mode) {
                    Label("Side by side", systemImage: "square.split.2x1").tag("side")
                    Label("Blink", systemImage: "eye").tag("blink")
                    Label("Swipe", systemImage: "rectangle.split.2x1.slash").tag("swipe")
                    Label("Overlay", systemImage: "circle.dashed.rectangle").tag("overlay")
                }
                .pickerStyle(.segmented)
                .help("Side by side · Blink (hold Space for the simulation) · Swipe (drag the divider, ← →) · Overlay (outlines on the image)")
                if store.mode == "side" {
                    Button { store.swapped.toggle() } label: { Label("Swap", systemImage: "arrow.left.arrow.right") }
                        .help("Put the simulation on the left")
                }
                Toggle(isOn: $store.showOutlines) { Label("Outlines", systemImage: "circle.dashed") }
                    .help("Draw the simulated limb, terminator, grid, longitude 0, rings and moons (Options → Compare: which pictures and lines)")
                Button { Task { await store.save() } } label: { Label("Save pictures", systemImage: "square.and.arrow.down") }
                    .disabled(store.shown == nil || store.saving)
                    .help("Write the simulation and the comparison pictures into the folder's simulated/ (like derot simulate)")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Options", systemImage: "sidebar.trailing") }
            }
        }
        // runs when the tab is shown and again when an earlier step's outcome changes meanwhile
        .task(id: "\(app.process.savedGen)/\(app.derotate.outcomeGen)/\(app.measure.outcomeGen)") {
            // the newest outcome of the steps before this tab, once per change (a revisit sends nothing)
            let p = app.process, d = app.derotate, m = app.measure
            // every source's generation is recorded on each run, so a revisit finds nothing new; of
            // those that changed, the latest step wins (Process, then Derotate, then Measure)
            let newP = p.savedGen > 0 && p.savedGen != store.processGen
            let newD = d.outcomeFolder != nil && d.outcomeGen != store.derotateGen
            let newM = m.folder != nil && m.outcomeGen != store.measureGen
            store.processGen = p.savedGen
            store.derotateGen = d.outcomeGen
            store.measureGen = m.outcomeGen
            if newP, let s = p.lastSaved {
                await store.openFolder(URL(fileURLWithPath: s).deletingLastPathComponent().path, select: s)
            } else if newP, let f = p.animFolder {
                await store.openFolder(f)
            } else if newD, let f = d.outcomeFolder {
                await store.openFolder(f, select: d.outcomeImage)
            } else if newM, let f = m.folder {
                await store.openFolder(f, select: m.selection)
            }
        }
    }
}

/// The compare modes on one camera, so zoom and pan always stay in step:
/// side by side (two stages), blink, swipe and overlay (one stage each).
struct SimStage: View {
    @Environment(SimulationStore.self) private var store

    var body: some View {
        content
            .background(Theme.line)
            .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.fitRect).padding(14) }
            .overlay(alignment: .bottom) {
                HStack(spacing: 8) {
                    if store.rendering { ProgressView().controlSize(.mini) }
                    Text(store.status).font(.callout).lineLimit(1)
                }
                .padding(.horizontal, 14).padding(.vertical, 8)
                .glassEffect(.regular, in: .capsule)
                .padding(.bottom, 18)
            }
            .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
            .onChange(of: store.camera.scale, initial: true) { _, z in store.zoomChanged(z) }
            .task(id: "\(store.mode)/\(store.blinkSecs)") {
                guard store.mode == "blink" else { return }
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(store.blinkSecs))
                    if !Task.isCancelled { store.blinkSim.toggle() }
                }
            }
    }

    @ViewBuilder private var content: some View {
        let img = store.shown?.image, sim = store.shown?.sim
        switch store.mode {
        case "blink":
            let up = store.blinkSim || store.holdSim
            stage(up ? sim : img, title: up ? "Simulation" : "Image", drives: true, handlers: holdSpace, isSim: up)
        case "swipe":
            stage(img, title: store.dividerHorizontal ? "Image ↑  ·  Simulation ↓" : "Image  |  Simulation",
                  drives: true, handlers: swipeHandlers, swipe: true)
        case "overlay":
            stage(img, title: "Image with the simulation's outlines", drives: true, overlayMode: true)
        default:
            HStack(spacing: 1) {   // equal panes: the left one sets the shared camera's size
                stage(store.swapped ? sim : img, title: store.swapped ? "Simulation" : "Image", drives: true,
                      isSim: store.swapped)
                stage(store.swapped ? img : sim, title: store.swapped ? "Image" : "Simulation", drives: false,
                      isSim: !store.swapped)
            }
        }
    }

    /// Blink: hold Space to keep the simulation up.
    private var holdSpace: StageHandlers {
        var h = StageHandlers()
        h.key = { e in
            guard e.keyCode == 49 else { return false }
            store.holdSim = true
            return true
        }
        h.keyUp = { e in
            guard e.keyCode == 49 else { return false }
            store.holdSim = false
            return true
        }
        return h
    }

    /// Swipe: drag moves the divider, ← → (↑ ↓ when horizontal) nudge it, ⇧ by 10 px.
    private var swipeHandlers: StageHandlers {
        var h = StageHandlers()
        h.canDrag = { true }
        h.drag = { d in store.moveDivider(by: Double(store.dividerHorizontal ? d.height : d.width)) }
        h.key = { e in
            let step = e.modifierFlags.contains(.shift) ? 10.0 : 1.0
            switch e.keyCode {
            case 123 where !store.dividerHorizontal, 126 where store.dividerHorizontal: store.moveDivider(by: -step); return true
            case 124 where !store.dividerHorizontal, 125 where store.dividerHorizontal: store.moveDivider(by: step); return true
            default: return false
            }
        }
        return h
    }

    private func stage(_ image: NSImage?, title: String, drives: Bool, handlers: StageHandlers = StageHandlers(),
                       swipe: Bool = false, overlayMode: Bool = false, isSim: Bool = false) -> some View {
        // the outlines go on the pictures chosen (overlay: always; swipe: across both halves)
        let lined = overlayMode || (store.showOutlines
            && (swipe || store.outlinesOn == "both" || (store.outlinesOn == "simulation") == isSim))
        return ImageStage(image: image, pixelSize: store.camera.imageSize, camera: store.camera, fitRect: store.fitRect,
                   handlers: handlers, drivesCamera: drives, smooth: isSim) { cam in
            ZStack {
                if swipe, let sim = store.shown?.sim {
                    SimPicture(image: sim, size: store.camera.imageSize, xform: cam.xform,
                               clip: store.dividerAt, horizontal: store.dividerHorizontal)
                }
                if overlayMode, store.blend > 0, let sim = store.shown?.sim {
                    SimPicture(image: sim, size: store.camera.imageSize, xform: cam.xform).opacity(store.blend)
                }
                if lined, let o = store.shown?.reply.outlines {
                    SimOutlineLayer(outlines: o, xform: cam.xform, layers: store.layers, labels: overlayMode)
                }
            }
        }
        .overlay(alignment: .topLeading) {
            Text(title).font(Theme.brand(12, .medium))
                .padding(.horizontal, 12).padding(.vertical, 6)
                .glassEffect(.regular, in: .capsule)
                .padding(14)
        }
    }
}

/// The simulation drawn over the stage's image, optionally only past a divider (swipe).
struct SimPicture: View {
    let image: NSImage
    let size: CGSize
    let xform: StageXform
    var clip: Double?
    var horizontal = false

    var body: some View {
        let img = Image(nsImage: image).interpolation(.high)   // a rendered picture, maybe finer than the image
        Canvas { ctx, canvas in
            let r = CGRect(origin: xform.offset, size: CGSize(width: size.width * xform.scale, height: size.height * xform.scale))
            if let c = clip {
                let v = xform.toView(horizontal ? 0 : c - 0.5, horizontal ? c - 0.5 : 0)
                let keep = horizontal
                    ? CGRect(x: 0, y: v.y, width: canvas.width, height: max(0, canvas.height - v.y))
                    : CGRect(x: v.x, y: 0, width: max(0, canvas.width - v.x), height: canvas.height)
                var inner = ctx
                inner.clip(to: Path(keep))
                inner.draw(img, in: r)
                // the divider
                let line = horizontal
                    ? Path(CGRect(x: 0, y: v.y - 0.75, width: canvas.width, height: 1.5))
                    : Path(CGRect(x: v.x - 0.75, y: 0, width: 1.5, height: canvas.height))
                ctx.fill(line, with: .color(Theme.astro))
            } else {
                ctx.draw(img, in: r)
            }
        }
    }
}

/// The simulated outlines in image px, drawn in the stage's view coordinates (crisp at any zoom).
struct SimOutlineLayer: View {
    let outlines: SimOutlines
    let xform: StageXform
    var layers: Set<String> = ["limb", "terminator", "grid", "lon0", "rings", "moons"]
    var labels = false
    static let lon0Ink = Color(red: 0.92, green: 0.25, blue: 0.2)

    var body: some View {
        Canvas { ctx, _ in
            func stroke(_ lines: [[[Double]]], _ color: Color, _ width: CGFloat, closed: Bool = false, dash: [CGFloat] = []) {
                for line in lines where line.count > 1 {
                    var p = Path()
                    for (i, q) in line.enumerated() where q.count >= 2 {
                        let v = xform.toView(q[0], q[1])
                        i == 0 ? p.move(to: v) : p.addLine(to: v)
                    }
                    if closed { p.closeSubpath() }
                    ctx.stroke(p, with: .color(color), style: StrokeStyle(lineWidth: width, dash: dash))
                }
            }
            if layers.contains("grid") { stroke(outlines.graticule, Theme.ink.opacity(0.28), 0.7) }
            if layers.contains("terminator") { stroke(outlines.terminator, Theme.astro.opacity(0.9), 1.2, dash: [4, 3]) }
            if layers.contains("cm") { stroke(outlines.cm, Theme.astro, 1.2) }
            if layers.contains("lon0"), let l = outlines.lon0 { stroke(l, Self.lon0Ink, 1.6) }
            if layers.contains("rings") {
                stroke(outlines.ringEdges, Theme.ink.opacity(0.7), 1)
                stroke(outlines.ringShadow, Theme.ink.opacity(0.45), 1, dash: [3, 3])
            }
            if layers.contains("limb") { stroke(outlines.limb, Theme.ink.opacity(0.9), 1.2, closed: true) }
            guard layers.contains("moons") else { return }
            for (marks, color, isShadow) in [(outlines.moons, Theme.ink, false), (outlines.shadows, Theme.astro, true)] {
                for m in marks {
                    let c = xform.toView(m.x, m.y)
                    let r = max(3, m.r * xform.scale + 2)
                    ctx.stroke(Path(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r)),
                               with: .color(color), lineWidth: 1)
                    if labels {
                        let t = Text(isShadow ? "\(m.name) shadow" : m.name).font(.system(size: 11, weight: .medium)).foregroundStyle(color)
                        // moon names above, shadow names below, so a transit's pair never overlaps
                        ctx.draw(t, at: CGPoint(x: c.x, y: isShadow ? c.y + r + 8 : c.y - r - 8))
                    }
                }
            }
        }
    }
}

struct SimInspector: View {
    @Environment(SimulationStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Form {
            Section("Surface") {
                Picker("Map", selection: $store.texture) {
                    Text("Auto").tag("auto")
                    Text("None (plain disc)").tag("none")
                    ForEach(store.sources?.maps ?? [], id: \.path) { m in
                        Text(mapLabel(m)).tag(m.path)
                    }
                }
                .help("Auto takes the image's night map, else a combined map, nearest in time")
                if let a = store.sources?.auto, store.texture == "auto" {
                    Text(a.reason).font(.caption).foregroundStyle(.secondary)
                }
                ForEach((store.sources?.refmaps ?? []).filter { $0.available && !$0.installed }, id: \.id) { r in
                    Button {
                        Task { await store.fetchRefMap(r.id) }
                    } label: {
                        Label("Download \(r.title)\(r.size.map { String(format: " (%.0f MB)", Double($0) / 1e6) } ?? "")",
                              systemImage: "arrow.down.circle")
                    }
                    .disabled(store.fetching != nil)
                    .help("\(r.source). \(r.licence). Downloaded once, checked against its checksum, then used offline")
                }
                if let f = store.fetching {
                    HStack { ProgressView().controlSize(.mini); Text(f).font(.caption).lineLimit(1) }
                }
                Toggle("Processed map", isOn: $store.processedMap)
                    .help("Use the map's newest processed version (Process tab). Off: the original, which keeps the stacks' colour")
                LabeledContent("Longitude offset") {
                    HStack {
                        SteppedSlider(value: $store.lonOffset, range: -180...180, step: 0.5)
                        Text(String(format: "%+.1f°", store.lonOffset)).font(.caption.monospacedDigit()).frame(width: 52, alignment: .trailing)
                    }
                }
                .help("Turn the map's longitudes (a map from another date, or a drifting system)")
                HStack {
                    Button("Reset") { store.lonOffset = 0; store.offsetNote = nil }
                        .disabled(store.lonOffset == 0)
                        .help("Back to the map's own longitudes (offset 0)")
                    Button {
                        Task { await store.fitOffset() }
                    } label: {
                        if store.fittingOffset { ProgressView().controlSize(.mini) } else { Text("Fit to image") }
                    }
                    .disabled(store.fittingOffset || store.shown == nil || store.texture == "none")
                    .help("Turn the map until the simulation matches the image best (searched round the whole planet)")
                }
                if let n = store.offsetNote { Text(n).font(.caption).foregroundStyle(.secondary) }
                Picker("Colour", selection: $store.colour) {
                    Text("Auto").tag("auto"); Text("Map").tag("map"); Text("Image").tag("image")
                }
                .pickerStyle(.segmented)
                .help("Map: the map's own colours. Image: the map's brightness in the image's colour (Auto uses it for reference maps, whose narrow filters tint the belts)")
            }
            Section("Light") {
                Picker("Shading", selection: $store.shading) {
                    Text("Phase").tag("phase"); Text("Limb").tag("limb"); Text("Flat").tag("flat")
                }
                .pickerStyle(.segmented)
                .help("Phase: lit by the Sun with the terminator; Limb: limb darkening only; Flat: no shading")
                Picker("Limb darkening", selection: $store.ldMode) {
                    Text("From the image").tag("fit"); Text("From the map").tag("map"); Text("Fixed").tag("fixed")
                }
                if store.ldMode == "fixed" {
                    LabeledContent("k") {
                        HStack {
                            SteppedSlider(value: $store.ldK, range: 0.3...1.3, step: 0.01)
                            Text(String(format: "%.2f", store.ldK)).font(.caption.monospacedDigit()).frame(width: 40, alignment: .trailing)
                        }
                    }
                    .help("Minnaert k: 0.5 strong darkening toward the limb, 1 none")
                }
            }
            if store.isSaturn {
                Section("Rings") {
                    Picker("Rings", selection: $store.rings) {
                        Text("Auto").tag("auto"); Text("Ring map").tag("map"); Text("Nominal").tag("nominal"); Text("Off").tag("off")
                    }
                    .help("Ring map: the night's ring map; Nominal: published optical depths and a brightness model fitted on real nights")
                }
            }
            Section("Moons") {
                Toggle("Moons", isOn: $store.moons)
                Toggle("Moon shadows", isOn: $store.moonShadows)
            }
            Section("Look") {
                Toggle("Match the image's levels", isOn: $store.matchLevels)
                Toggle("Match the image's sharpness", isOn: $store.matchBlur)
                    .help("Blur the simulation like the image's limb (the map's interior already holds the seeing)")
                LabeledContent("Grid") {
                    HStack {
                        SteppedSlider(value: $store.gridDeg, range: 5...45, step: 5)
                        Text("\(Int(store.gridDeg))°").font(.caption.monospacedDigit()).frame(width: 32, alignment: .trailing)
                    }
                }
                .help("Spacing of the outlines' latitude and longitude lines")
            }
            SimCompareSection()
            if let r = store.shown?.reply { SimFacts(reply: r) }
        }
        .formStyle(.grouped)
    }

    private func mapLabel(_ m: SimMap) -> String {
        let name = URL(fileURLWithPath: m.path).deletingPathExtension().lastPathComponent
        let gap = m.gapDays.map { String(format: " · %+.1f d", $0) } ?? ""
        let kind = m.kind == "reference" ? "Reference: " : m.kind == "user" ? "Added: " : ""
        return "\(kind)\(name)\(gap)"
    }
}

/// What each compare mode draws, and which pictures Save writes.
struct SimCompareSection: View {
    @Environment(SimulationStore.self) private var store

    private func layer(_ key: String, _ title: String) -> some View {
        Toggle(title, isOn: Binding(get: { store.layers.contains(key) },
                                    set: { if $0 { store.layers.insert(key) } else { store.layers.remove(key) } }))
    }

    private func kind(_ key: String, _ title: String) -> some View {
        Toggle(title, isOn: Binding(get: { store.saveKinds.contains(key) },
                                    set: { if $0 { store.saveKinds.insert(key) } else { store.saveKinds.remove(key) } }))
    }

    var body: some View {
        @Bindable var store = store
        Section("Compare") {
            switch store.mode {
            case "blink":
                LabeledContent("Each picture") {
                    HStack {
                        SteppedSlider(value: $store.blinkSecs, range: 0.2...2, step: 0.1)
                        Text(String(format: "%.1f s", store.blinkSecs)).font(.caption.monospacedDigit()).frame(width: 40, alignment: .trailing)
                    }
                }
                Text("Hold Space on the picture to keep the simulation up.").font(.caption).foregroundStyle(.secondary)
            case "swipe":
                Toggle("Horizontal divider", isOn: $store.dividerHorizontal)
                    .onChange(of: store.dividerHorizontal) { store.divider = nil }
                Button("Divider through the planet") { store.divider = nil }
                Text("Drag on the picture to move the divider; arrow keys nudge it (⇧ by 10 px).").font(.caption).foregroundStyle(.secondary)
            case "overlay":
                LabeledContent("Simulation") {
                    HStack {
                        SteppedSlider(value: $store.blend, range: 0...1, step: 0.05)
                        Text("\(Int((store.blend * 100).rounded())) %").font(.caption.monospacedDigit()).frame(width: 40, alignment: .trailing)
                    }
                }
                .help("Blend the simulation over the image")
            default:
                Toggle("Simulation on the left", isOn: $store.swapped)
            }
            if store.mode == "overlay" || store.showOutlines || store.saveOutlinesOn != "none" {
                DisclosureGroup("Outlines", isExpanded: $store.outlinesExpanded) {
                    if store.mode == "side" || store.mode == "blink" {
                        Picker("On", selection: $store.outlinesOn) {
                            Text("Image").tag("image"); Text("Simulation").tag("simulation"); Text("Both").tag("both")
                        }
                        .pickerStyle(.segmented)
                    }
                    layer("limb", "Limb")
                    layer("terminator", "Terminator")
                    layer("lon0", "Longitude 0 (red)")
                    layer("cm", "Central meridian")
                    layer("grid", "Latitude and longitude grid")
                    if store.isSaturn { layer("rings", "Ring edges and ring shadow") }
                    layer("moons", "Moons and shadows")
                }
            }
        }
        Section("Save pictures") {
            Picker("Outlines on", selection: $store.saveOutlinesOn) {
                Text("None").tag("none"); Text("Image").tag("image"); Text("Simulation").tag("simulation"); Text("Both").tag("both")
            }
            .help("Which pictures of side by side, swipe and blink get the outlines chosen above (the overlay picture always has them)")
            kind("side", "Side by side")
            kind("overlay", "Outlines on the image")
            kind("swipe", "Swipe (half and half)")
            kind("blink", "Blink animation (WebP)")
            Button("Save pictures") { Task { await store.save() } }
                .disabled(store.shown == nil || store.saving || store.saveKinds.isEmpty)
                .help("Into the image folder's simulated/, with the simulation itself and its settings (.sim.json)")
        }
    }
}

struct SimFacts: View {
    let reply: SimReply

    private func n(_ k: String) -> Double? { reply.facts[k]?.double }
    private func str(_ k: String) -> String { reply.facts[k]?.string ?? "" }

    /// (label, value) rows, worked out before the view so the type checker stays quick.
    private var rows: [(String, String)] {
        var out: [(String, String)] = []
        if let cm = n("cm") { out.append(("CM", String(format: "%.1f° (System %@)", cm, str("system")))) }
        if let p = n("pole_pa") { out.append(("P", String(format: "%.2f°", p))) }
        if let de = n("de"), let ds = n("ds") { out.append(("De / Ds", String(format: "%+.2f° / %+.2f°", de, ds))) }
        if let ph = n("phase_angle"), ph > 0.5, let lit = n("illuminated_fraction") {
            out.append(("Phase", String(format: "%.1f° (%.1f %% lit)", ph, lit * 100)))
        }
        let tex = reply.facts["texture"]?.string.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "none"
        out.append(("Surface", tex))
        if let g = n("map_gap_days") { out.append(("Map date", String(format: "%+.1f days from the image", g))) }
        if let c = reply.facts["map_credit"]?.string, !c.isEmpty { out.append(("Map credit", c)) }
        if let r = reply.facts["rings"]?.string, r != "off" { out.append(("Rings", r)) }
        if let k = n("ld_k") { out.append(("Limb darkening", String(format: "k %.2f (%@)", k, str("ld_k_source")))) }
        if let b = n("blur_px"), b > 0 { out.append(("Blur", String(format: "%.2f px", b))) }
        out.append(("Match", reply.match.map { String(format: "%.3f", $0) } ?? "–"))
        return out
    }

    var body: some View {
        Section("At the image's time") {
            ForEach(rows, id: \.0) { r in
                LabeledContent(r.0) { Text(r.1).font(.callout.monospacedDigit()).textSelection(.enabled) }
            }
            ForEach(reply.warnings, id: \.self) { w in
                Label(w, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(Theme.run)
            }
        }
    }
}
