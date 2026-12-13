import AppKit
import SwiftUI

// MARK: - store: planet map, globe, Venus map kinds

extension DerotateStore {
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

    /// The night's newest saved map (`<folder>/maps/*_map_<system>.tif`), so Maps shows what is there
    /// instead of "No map yet" (ux-audit-2 I5). Venus UV + IR nights are left to Make map.
    static let mapAccept = OpenAccept(folders: true, types: ["tif", "tiff"])

    /// One map .tif opened by hand (Maps' left panel): its previews, coverage and globe.
    func openMap(_ tif: String) async {
        let url = URL(fileURLWithPath: tif)
        mapTif = tif
        mapShown = nil
        mapKind = "colour"
        mapKindTifs = ["colour": tif]
        mapPreviews = [:]
        let cov = url.deletingPathExtension().path + "_coverage.png"
        mapCoverage = FileManager.default.fileExists(atPath: cov) ? cov : nil
        mapOutDir = url.deletingLastPathComponent().path
        mapStatus = "Opened map: \(url.lastPathComponent)"
        await refreshMapVersion()
        mapOnStage = nil
        if let first = ["cyl", "north", "south"].first(where: { mapPreviews[$0] != nil }) { showMap(first) }
        else if mapPreviews.isEmpty { error = "No map pictures beside \(url.lastPathComponent): open a map .tif made by Make map" }
    }

    func loadExistingMap() async {
        guard mapTif == nil, uvirRoot == nil, let f = folder else { return }
        let dir = URL(fileURLWithPath: f).appendingPathComponent("maps")
        let fm = FileManager.default
        guard let names = try? fm.contentsOfDirectory(atPath: dir.path) else { return }
        let maps = names.filter { n in
            n.hasSuffix(".tif") && n.contains("_map_")
                && !["_north", "_south", "_rings", "_proc", "_UV", "_IR", "_Clouds_UVIR"].contains { n.contains($0) }
        }
        func mtime(_ n: String) -> Date {
            ((try? fm.attributesOfItem(atPath: dir.appendingPathComponent(n).path))?[.modificationDate] as? Date) ?? .distantPast
        }
        guard let newest = maps.max(by: { mtime($0) < mtime($1) }) else { return }
        let tif = dir.appendingPathComponent(newest).path
        mapTif = tif
        mapShown = nil
        mapKind = "colour"
        mapKindTifs = ["colour": tif]
        let cov = dir.appendingPathComponent(String(newest.dropLast(4)) + "_coverage.png").path
        mapCoverage = fm.fileExists(atPath: cov) ? cov : nil
        mapOutDir = dir.path
        mapStatus = "Saved map: \(newest)"
        await refreshMapVersion()
        if mapOnStage == nil, let first = ["cyl", "north", "south"].first(where: { mapPreviews[$0] != nil }) { showMap(first) }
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
        mapImage = img
        mapImageSize = size
        mapCamera.imageSize = size
        mapCamera.show(CGRect(origin: .zero, size: size))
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
}
