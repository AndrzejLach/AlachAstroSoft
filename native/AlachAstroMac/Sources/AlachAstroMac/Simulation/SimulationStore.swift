import AppKit
import SwiftUI

// MARK: - store

@MainActor @Observable
final class SimulationStore {
    let service: DerotService
    let camera = StageCamera()

    var folder: String?
    var files: [SimFile] = []
    var path: String?
    /// The "Moment" source (planet + time, no image), handed over from Ephemeris; nil: an image.
    var moment: SimMoment?
    /// The open session's folder (its maps, and its camera orientation for a moment).
    @ObservationIgnored var sessionRoot: () -> String? = { nil }
    var sources: SimSources?
    var shown: SimShown?
    var matches: [String: Double] = [:]
    var rendering = false
    var error: String?
    var status = "Open a folder of measured images (or finish a step before this tab)."
    var saving = false
    /// The "Save pictures" sheet (ux-audit-2 I4: what gets written is chosen there, not in the inspector).
    var showSaveSheet = false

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

    @ObservationIgnored var cache: [String: SimShown] = [:]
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

    static let accept = OpenAccept(folders: true, types: OpenAccept.images)

    /// The left panel's open control: a folder, or one image (its folder is listed, the image
    /// simulated even when the folder's list prefers its twin).
    func openInput(_ p: String) async {
        if isDirectory(p) { await openFolder(p); return }
        await openFolder(URL(fileURLWithPath: p).deletingLastPathComponent().path, select: p)
        if path != p { await open(p) }
    }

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
        guard p != path || shown == nil || moment != nil else { return }
        moment = nil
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
        guard fetching == nil, moment != nil || path != nil else { return }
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
            if moment != nil { await render() } else if let p = path { await open(p) }
        } catch { self.error = error.localizedDescription }
    }

    private func changed() {
        guard !restoring, path != nil || moment != nil else { return }
        debounce?.cancel()
        debounce = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(250))
            guard !Task.isCancelled else { return }
            await self?.render()
        }
    }

    /// One request in flight; a change meanwhile renders again afterwards (the newest wins).
    func render() async {
        if let m = moment { await renderMoment(m); return }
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

    // MARK: moment (no image)

    /// Show the planet at a moment (Ephemeris "Open in Simulation"): only the simulation, no compare.
    func openMoment(_ m: SimMoment) async {
        moment = m
        path = nil
        shown = nil
        sources = nil
        error = nil
        restoring = true
        if texture != "auto" && texture != "none" { texture = "auto" }
        if m.planet != "saturn" { rings = "auto" }
        lonOffset = 0
        restoring = false
        status = m.title
        await render()
    }

    private func momentKey(_ m: SimMoment) -> String {
        cacheKey("moment|\(m.planet)|\(m.time)|\(m.orientation)|\(sessionRoot() ?? "")")
    }

    private func renderMoment(_ m: SimMoment) async {
        let key = momentKey(m)
        if let c = cache[key] { showMoment(c, m); return }
        if inFlight { again = true; return }
        inFlight = true
        rendering = true
        defer { inFlight = false; rendering = false }
        do {
            var body = options
            body["planet"] = .string(m.planet)
            body["time"] = .string(m.time)
            body["orientation"] = .string(m.orientation)
            body["size"] = .number(800)
            if let r = sessionRoot() { body["session"] = .string(r) }
            requests += 1
            let r: SimMomentReply = try await service.postJSON("api/simulate/moment", body, snake: false)
            guard let sim = NSImage(contentsOfFile: r.simPng) else {
                error = "The simulation picture could not be read (\(r.simPng))."
                return
            }
            let s = SimShown(reply: r.asReply, image: sim, sim: sim)
            sources = r.asSources
            cache[key] = s
            if cache.count > 64 { cache.removeAll() }
            if moment == m && momentKey(m) == key { showMoment(s, m) }
            error = nil
        } catch {
            if moment == m { self.error = error.localizedDescription }
        }
        if again { again = false; await render() }
    }

    private func showMoment(_ s: SimShown, _ m: SimMoment) {
        let first = shown == nil || camera.imageSize != CGSize(width: s.reply.width, height: s.reply.height)
        shown = s
        camera.imageSize = CGSize(width: s.reply.width, height: s.reply.height)
        if first { camera.show(fitRect) }
        status = m.title + " · " + texName(s.reply.facts["texture"]?.string) + (s.reply.cached ? " · cached" : "")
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
