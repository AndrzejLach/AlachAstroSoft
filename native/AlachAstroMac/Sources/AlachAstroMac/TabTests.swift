import AppKit

/// Self-test checks for the tabs after Measure (run by `SelfTest` on the measured session).
@MainActor enum TabTests {
    typealias Test = @MainActor (AppModel, String) async -> Void
    static var all: [(AppTab, Test)] { [(.ephemeris, firstRun), (.capture, cameraContract), (.capture, capture), (.capture, capturePlan), (.capture, captureRecord), (.capture, captureADC), (.capture, captureFocus), (.collimate, collimateCamera), (.ephemeris, ephemeris), (.ephemeris, equipment), (.night, night), (.derotate, derotate), (.derotate, venus), (.process, process), (.simulation, simulation), (.stack, stack), (.collimate, collimate), (.maps, openInputs)] }

    static func check(_ c: Bool, _ what: String) { SelfTest.check(c, what) }

    /// Venus UV + IR (make_selftest_session.py's venus/AS_P25, no filters in the names): filter
    /// table -> save + ghost removal -> chips -> colour image -> UV, IR and colour maps.
    static func venus(_ app: AppModel, _ folder: String) async {
        let night = folder + "/venus/AS_P25"
        guard FileManager.default.fileExists(atPath: night) else { check(false, "venus: no synthetic Venus night"); return }
        let u = app.uvir
        await u.openTable(for: night)
        check(u.venus && u.layout == "untagged" && u.showFilters, "venus: untagged night opens the filter table")
        await u.suggest()
        let truth = ["1840_0": "IR", "1842_0": "UV", "1844_0": "IR", "1846_0": "UV",
                     "1848_0": "IR", "1850_0": "UV", "1852_0": "IR", "1854_0": "UV"]
        check(u.rows.count == 8 && u.rows.allSatisfy { truth[$0.tag] == $0.choice },
              "venus: filters suggested from the ghost (\(u.rows.map { $0.tag + "=" + $0.choice }.joined(separator: " ")))")
        await u.saveAndClean()
        check(u.tagged && u.deghosted, "venus: table saved, folder split, ghost removed (\(u.tableStatus))")
        check(u.ghosts.count == 4 && u.ghosts.allSatisfy(\.ok), "venus: 4 UV stacks cleaned")
        check(u.ghostImage != nil, "venus: ghost before / after picture")
        u.showFilters = false
        let out = await u.compose(reference: nil)
        check(out.count == 2 && out.allSatisfy { FileManager.default.fileExists(atPath: $0) },
              "venus: colour image raw + preview (\(u.colourStatus))")
        let d = app.derotate
        let saved = d.folder
        await d.open(u.uvDir ?? night)   // measured by the colour step
        await app.uvirSheetClosed()
        check(u.filters.count == 16, "venus: a filter chip for every stack file (\(u.filters.count))")
        check(d.uvirRoot != nil && d.uvirRoot == u.root, "venus: Derotate knows the UV + IR night")
        if let p = out.first { d.showColour(p) }
        check(d.image != nil && d.colourOnStage != nil, "venus: colour image on the stage")
        d.mapProj = ["cyl"]
        d.mapRes = 0.5
        await d.makeMap()
        check(d.mapTif?.hasSuffix("_UVIR.tif") == true && d.hasMapKinds, "venus: colour map + UV / IR maps (\(d.mapStatus))")
        d.setMapKind("UV")
        check(d.mapTif?.contains("/filters/UV/") == true, "venus: UV map shown")
        d.setMapKind("colour")
        await waitFor(5) { d.mapTif?.hasSuffix("_UVIR.tif") == true }
        check(d.mapTif?.hasSuffix("_UVIR.tif") == true, "venus: back to the colour map")
        if let f = saved { await d.open(f); await app.uvir.refresh(f); d.uvirRoot = nil }   // the next tests' session
    }

    static func waitFor(_ secs: Double, _ cond: @MainActor () -> Bool) async { await SelfTest.waitFor(secs, cond) }

    static func utc(_ s: String) -> Date {
        let f = ISO8601DateFormatter()
        f.timeZone = TimeZone(identifier: "UTC")
        return f.date(from: s + "Z")!
    }

    /// The live globe stands in for the picture: it must look like it (same place, same turn), and
    /// after the moment moves, like the new picture. Only with a map (a plain disc has no globe).
    static func liveGlobeChecks(_ e: EphemerisStore) async {
        guard let d = e.disc, d.globe != nil, let img = e.discImage else { return }
        let n = 160
        func grey(_ i: NSImage?) -> [Float] {
            guard let cg = i?.cgImage(forProposedRect: nil, context: nil, hints: nil),
                  let ctx = CGContext(data: nil, width: n, height: n, bitsPerComponent: 8, bytesPerRow: n,
                                      space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0) else { return [] }
            ctx.interpolationQuality = .high
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: n, height: n))
            guard let p = ctx.data?.assumingMemoryBound(to: UInt8.self) else { return [] }
            return (0..<n * n).map { Float(p[$0]) }
        }
        // inside the disc only (the sky would make any two discs alike)
        func corr(_ a: [Float], _ b: [Float]) -> Double {
            guard a.count == b.count, !a.isEmpty else { return 0 }
            let idx = b.indices.filter { b[$0] > 40 && a[$0] > 40 }
            guard idx.count > 100 else { return 0 }
            let ma = idx.reduce(Float(0)) { $0 + a[$1] } / Float(idx.count)
            let mb = idx.reduce(Float(0)) { $0 + b[$1] } / Float(idx.count)
            var sab: Float = 0, saa: Float = 0, sbb: Float = 0
            for i in idx { let x = a[i] - ma, y = b[i] - mb; sab += x * y; saa += x * x; sbb += y * y }
            return Double(sab / max((saa * sbb).squareRoot(), 1e-6))
        }
        let still = grey(e.liveGlobe.snapshot(size: d.width))
        let c0 = corr(still, grey(img))
        check(c0 > 0.8, "planner: live globe matches the picture (correlation \(String(format: "%.3f", c0)))")
        // a mirrored picture (camera orientation of a mirrored night) is drawn flipped
        if let g = d.globe, let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil),
           let ctx = CGContext(data: nil, width: cg.width, height: cg.height, bitsPerComponent: 8, bytesPerRow: 0,
                               space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) {
            ctx.translateBy(x: CGFloat(cg.width), y: 0); ctx.scaleBy(x: -1, y: 1)
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: cg.width, height: cg.height))
            let flipped = ctx.makeImage().map { NSImage(cgImage: $0, size: NSSize(width: cg.width, height: cg.height)) }
            let probe = LiveGlobeModel()
            probe.load(g.mirroredCopy(width: d.width))
            let cm = corr(grey(probe.snapshot(size: d.width)), grey(flipped))
            check(probe.info?.mirrored == true && cm > 0.8, "planner: mirrored live globe matches the flipped picture (correlation \(String(format: "%.3f", cm)))")
            if let dir = ProcessInfo.processInfo.environment["DEROT_SELFTEST_GLOBE_PNG"] {
                for (name, im) in [("picture", img), ("globe", e.liveGlobe.snapshot(size: d.width)), ("mirrored", probe.snapshot(size: d.width))] {
                    if let t = im?.tiffRepresentation, let rep = NSBitmapImageRep(data: t),
                       let png = rep.representation(using: .png, properties: [:]) {
                        try? png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("live-\(name).png"))
                    }
                }
            }
        }
        // Saturn: the rings in the globe's equator, framed like the picture's
        let body: [String: JSONValue] = ["planet": .string("saturn"), "time": .string(d.time), "orientation": .string("sky"),
                                         "size": .number(560), "texture": .string("auto"), "rings": .string("auto"), "moons": .bool(false)]
        if let r: SimMomentReply = try? await e.service.postJSON("api/simulate/moment", body, snake: false), let g = r.globe {
            let probe = LiveGlobeModel()
            probe.load(g)
            let shot = probe.snapshot(size: r.width)
            let cs = corr(grey(shot), grey(NSImage(contentsOfFile: r.simPng)))
            check(g.rings != nil && cs > 0.8, "planner: Saturn live globe with rings matches its picture (correlation \(String(format: "%.3f", cs)))")
            if let dir = ProcessInfo.processInfo.environment["DEROT_SELFTEST_GLOBE_PNG"],
               let t = shot?.tiffRepresentation, let rep = NSBitmapImageRep(data: t), let png = rep.representation(using: .png, properties: [:]) {
                try? png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("live-saturn-globe.png"))
                try? FileManager.default.removeItem(atPath: dir + "/live-saturn-picture.png")
                try? FileManager.default.copyItem(atPath: r.simPng, toPath: dir + "/live-saturn-picture.png")
            }
        }
        let t0 = e.cursor
        e.cursor = t0.addingTimeInterval(40 * 60)   // the globe turns at once, the picture comes later
        check(e.liveShown, "planner: live globe shown while the moment moves")
        let turned = e.liveGlobe.snapshot(size: d.width)
        e.momentTask?.cancel()
        await e.loadDisc()
        // the moons move with the time too: the first picture's track, 40 min on, against the new picture
        if let tr = d.moonTrack, let now = e.disc?.outlines.moons {
            let moved = tr.at(t0.addingTimeInterval(40 * 60))
            let worst = now.compactMap { m in moved.first { $0.name == m.name }.map { hypot($0.x - m.x, $0.y - m.y) } }.max() ?? 99
            check(moved.count == now.count && worst < 1, "planner: moon track 40 min on matches the picture's moons (worst \(String(format: "%.2f", worst)) px)")
        }
        let later = grey(e.discImage)
        let c1 = corr(grey(turned), later), cStill = corr(still, later)
        check(c1 > 0.8 && c1 > cStill + 0.03 && !e.liveShown,
              "planner: turned live globe matches the picture 40 min later (correlation \(String(format: "%.3f", c1)), unturned \(String(format: "%.3f", cStill)))")
        e.cursor = t0
        e.momentTask?.cancel()
        await e.loadDisc()
    }

    static func ephemeris(_ app: AppModel, _ folder: String) async {
        let e = app.ephemeris
        await e.loadDefaults()
        e.planet = "saturn"; e.site = "geo"; e.step = "30m"; e.moons = true
        e.start = utc("2026-11-08T20:00:00"); e.end = utc("2026-11-08T21:00:00")
        await e.compute()
        check(e.geometry.rows.count == 3 && e.geometry.cols.prefix(2) == ["planet", "utc"],
              "ephemeris: 3 geometry rows (\(e.geometry.rows.count))")
        check(!e.moonTable.rows.isEmpty, "ephemeris: moon offsets (\(e.moonTable.rows.count) rows)")
        let utcCol = e.geometry.cols.firstIndex(of: "utc")!
        e.sort = [ColumnComparator(column: utcCol, order: .reverse)]
        check(e.geometry.rows.first?.cells[utcCol].string == "2026-11-08T21:00:00", "ephemeris: sort by column")
        check(e.tsv(Set(e.geometry.rows.map(\.id))).hasPrefix("planet\tutc"), "ephemeris: copy as TSV")
        e.step = "x"
        await e.compute()
        check(e.error != nil, "ephemeris: bad step reported")
        e.step = "10m"; e.error = nil
        await planner(app)
    }

    /// Night planner (E1): a made-up site at 50 N 10 E, Jupiter on the night of 2027-01-18
    /// (tests/test_ephem_night.py checks the same night against JPL Horizons).
    static func planner(_ app: AppModel) async {
        let e = app.ephemeris
        let mode = e.mode, site = e.plannerSite, planet = e.planet, orient = e.orientation
        defer { e.mode = mode; e.plannerSite = site; e.planet = planet; e.orientation = orient }
        e.mode = "planner"
        e.planet = "jupiter"
        e.plannerSite = "geo"
        await e.loadNight(force: true)
        check(e.plan?.needsSite == true, "planner: asks for a site without one")
        // saving a site in Settings loads the planner at once (only where no site is set: never touches a real one)
        if let st: SiteState = try? await app.service.getJSON("api/site"), st.lat == nil {
            e.plannerSite = "default"
            await e.loadNight(force: true)
            let _: SiteState? = try? await app.service.postJSON("api/site", ["lat": .number(50), "lon": .number(10), "elevation_m": .number(0)])
            await e.siteChanged()
            check(e.plan?.needsSite == false && e.verdict != nil, "planner: loads when the site is saved (\(e.plan?.note ?? "ok"))")
            let _: SiteState? = try? await app.service.postJSON("api/site", ["clear": .bool(true)])
            await e.siteChanged()
            check(e.plan?.needsSite == true, "planner: asks again when the site is cleared")
            e.plannerSite = "geo"
        }
        e.plannerSite = "50,10,0"
        e.night = utc("2027-01-18T00:00:00")
        await e.loadNight(force: true)
        check(e.plan?.planetTransit?.hasPrefix("2027-01-19T01:17") == true,
              "planner: Jupiter transits 01:17 UT (\(e.plan?.planetTransit ?? "nil"))")
        check((e.plan?.observableMinutes ?? 0) > 500, "planner: ~9.6 h observable (\(e.plan?.observableMinutes ?? 0) min)")
        check(e.plannerPoints.count == 289 && e.skyBands.count >= 9,
              "planner: timeline \(e.plannerPoints.count) samples, \(e.skyBands.count) sky bands")
        e.cursor = utc("2027-01-18T22:00:00")
        await e.loadMoment()
        let alt = e.moment?.sky?.altDeg ?? 0
        check(abs(alt - 36.34) < 0.05 && e.moment?.moons.count == 4, "planner: facts at 22:00 UT (alt \(alt))")
        // E2: the disc at the moment, in each orientation, and the hand-over to Simulation
        e.orientation = "axis"
        let zoomBefore = e.discZoom, namesBefore = e.discNames
        e.discZoom = 1
        e.momentTask?.cancel()
        e.discKey = ""
        await e.loadDisc()
        let moons = Set(e.disc?.outlines.moons.map(\.name) ?? [])
        let names = Set(e.disc?.features?.map(\.name) ?? [])
        check(names.isSuperset(of: ["NEB", "SEB", "EZ"]), "planner: disc names belts and zones (\(names.sorted()))")
        check(e.disc?.width == 560 && e.discImage != nil && moons == ["Io", "Europa", "Ganymede", "Callisto"],
              "planner: disc at the moment (\(e.discError ?? "\(e.disc?.width ?? 0) px, \(moons.sorted())"))")
        await liveGlobeChecks(e)
        // every planet has a public map: with none on this Mac the disc offers one to download
        if e.disc?.facts["texture"]?.string == nil {
            let offer = (e.disc?.refmaps ?? []).first { $0.available && !$0.installed }
            check(offer != nil, "planner: disc offers a reference map download (\(offer?.title ?? "none"))")
        }
        // zoom: the planet's radius follows the zoom in the same picture size
        func radius() -> Double {
            if case .object(let o)? = e.disc?.measurement, case .number(let r)? = o["eq_radius_px"] { return r }
            return 0
        }
        let r1 = radius()
        e.stepDiscZoom(1)
        await e.loadDisc()
        check(e.discZoom == 1.4 && abs(radius() / max(r1, 1) - 1.4) < 0.01 && e.disc?.width == 784,
              "planner: disc zoom 1.4x (radius \(Int(r1)) -> \(Int(radius())) px)")
        e.discZoom = 1
        e.orientation = "sky"
        e.momentTask?.cancel()
        await e.loadDisc()
        var rot: Double?
        if case .object(let o)? = e.disc?.measurement, case .number(let r)? = o["rotation_deg"] { rot = r }
        check(e.disc?.orientation == "sky" && rot == 0, "planner: disc north up (rotation \(rot ?? -1))")
        e.discZoom = zoomBefore; e.discNames = namesBefore  // the owner's settings (UserDefaults are shared)
        let sim = app.simulation
        let before = sim.path
        await sim.openMoment(e.simMoment)
        check(sim.moment != nil && sim.shown != nil && sim.sources?.planet == "jupiter" && sim.error == nil,
              "planner: moment opened in Simulation (\(sim.error ?? sim.status))")
        if let p = before { await sim.open(p) } else { sim.moment = nil; sim.shown = nil; sim.sources = nil }
        check(sim.moment == nil, "planner: an image replaces the moment in Simulation")
        e.moveCursor(minutes: 24 * 60)
        check(e.cursor == e.nightRange?.upperBound, "planner: the moment stays inside the night")
        await e.shiftNight(1)
        check(e.plan?.night == "2027-01-19", "planner: next night (\(e.plan?.night ?? "nil"))")
        // the verdict first (ephemeris-audit): a good night says how long and when, a bad one why,
        // and its moment stays out of daylight
        let good = e.verdict
        check(good?.observable == true && good?.title.hasSuffix("h observable") == true && good?.line.contains(" UT · ") == true,
              "planner: verdict on a good night (\(good?.title ?? "nil"), \(good?.line ?? ""))")
        e.night = utc("2032-02-01T00:00:00")
        await e.loadNight(force: true)
        let bad = e.verdict
        let cursorSun = e.plannerPoints.min { abs($0.t.timeIntervalSince(e.cursor)) < abs($1.t.timeIntervalSince(e.cursor)) }?.sunAlt ?? 99
        check(bad?.observable == false && bad?.line.contains("daylight") == true && cursorSun < -0.8333,
              "planner: not observable on 2032-02-01, moment out of daylight (\(bad?.line ?? "nil"); Sun \(cursorSun)°)")
        await e.loadMoment()
        check(e.momentWarning != nil && e.momentWarning?.hasPrefix("Daylight") == false,
              "planner: poor moment flagged (\(e.momentWarning ?? "none"))")
        // E3: the events of the coming nights, on the timeline, and going to one
        let kinds = e.eventKinds, only = e.observableOnly, nights = e.eventNights
        defer { e.eventKinds = kinds; e.observableOnly = only; e.eventNights = nights }
        e.eventKinds = ["transit", "shadow", "occultation", "eclipse", "double-shadow", "grs"]
        e.observableOnly = true
        e.eventNights = 7
        e.night = utc("2026-03-09T00:00:00")
        await e.loadNight(force: true)
        await e.loadEvents()
        let ev = e.events?.events ?? []
        let ioOcc = ev.first { $0.kind == "occultation" && $0.moons == ["Io"] && $0.night == "2026-03-09" }
        check(ioOcc?.start.time.hasPrefix("2026-03-09T20:46") == true && ioOcc?.end.hidden == true,
              "planner: events — Io occultation 20:46 UT, reappears hidden in eclipse (\(e.eventsError ?? ioOcc?.start.time ?? "none of \(ev.count)"))")
        check(e.nightEvents.contains { $0.kind == "grs" } && e.nightEvents.contains { $0.kind == "eclipse" },
              "planner: the night's events on the timeline (\(e.nightEvents.count))")
        check(e.shownEvents.allSatisfy { $0.observable != "none" }, "planner: only events that can be seen are listed")
        if let first = e.shownEvents.first(where: { $0.night == "2026-03-11" }) {
            await e.showEvent(first)
            check(e.nightString == "2026-03-11" && abs(e.cursor.timeIntervalSince(first.mid ?? .distantPast)) < 1
                  && e.events?.from.hasPrefix("2026-03-09") == true,
                  "planner: an event opens its night at its middle, the list stays (\(e.nightString))")
        } else {
            check(false, "planner: an event on 2026-03-11")
        }
        check(e.nextGRS != nil, "planner: the next GRS transit for the facts panel")
        // E6: the season strip around the shown night
        await e.loadSeason()
        let sn = e.season?.nights ?? []
        check(sn.count == 365 && sn.allSatisfy { $0.diameterArcsec > 0 } && sn.contains { $0.observableH > 0 },
              "planner: season strip of a year (\(sn.count) nights)")
        // E5: mutual events (Jupiter's equinox season 2026-27)
        e.eventKinds.formUnion(["mutual-occultation", "mutual-eclipse"])
        e.night = utc("2026-12-01T00:00:00")
        await e.loadNight(force: true)
        await e.loadEvents()
        let mut = e.events?.events.first { $0.kind.hasPrefix("mutual") && $0.peak != nil }
        check(mut != nil && mut!.title.contains("(") && (mut!.title.contains("occults") || mut!.title.contains("eclipses")),
              "planner: mutual events listed with type and peak (\(mut?.title ?? e.eventsError ?? "none"))")
        if let m = mut {
            await e.showEvent(m)
            check(abs(e.cursor.timeIntervalSince(PlannerTime.date(m.peak) ?? .distantPast)) < 1, "planner: a mutual event opens at its peak")
        }
        // E4: the moon strip of the shown night
        await e.loadStrip()
        let io = e.strip?.moons.first { $0.name == "Io" }
        check(e.strip?.moons.count == 4 && e.strip?.night == e.nightString && (io?.hidden.contains(1) ?? false),
              "planner: moon strip — 4 moons over the night, Io hidden for a while (\(e.strip?.moons.count ?? -1))")
        await fromWeb(e)
    }

    /// What came over from the AlachPlanets page (docs/design/ephemeris-from-web.md): facts, lines over
    /// the disc, stars, Play, Save picture, Coming nights and All planets.
    static func fromWeb(_ e: EphemerisStore) async {
        let zoom = e.discZoom, lines = e.discLines, kind = e.timeline, orient = e.orientation
        defer { e.discZoom = zoom; e.discLines = lines; e.timeline = kind; e.orientation = orient; e.discZoomTask?.cancel(); e.momentTask?.cancel() }
        e.planet = "saturn"
        e.night = utc("2026-12-28T00:00:00")
        await e.loadNight(force: true)
        e.cursor = utc("2026-12-28T17:30:00")   // high in the south: a dispersion to give
        e.momentTask?.cancel()
        await e.loadMoment()
        let f = e.moment?.facts
        check(f?.constellation == "Cetus" && abs((f?.magnitude ?? 9) - 0.8) < 0.3 && f?.dispersionArcsec != nil && e.moment?.skyMap?.count == 9,
              "ephemeris: facts at the moment (\(e.factsLine ?? "none"); red–blue \(f?.dispersionArcsec ?? -1)″, \(e.moment?.skyMap?.count ?? 0) bodies)")
        check(e.factsLine?.contains("red–blue") == true && e.plan?.best != nil, "ephemeris: facts under the verdict")
        // the view must not ask for more than the default window: it would be centred with both side panels cut off
        e.mode = "planner"
        try? await Task.sleep(for: .milliseconds(300))
        let need = NSApp.windows.first { $0.isVisible && $0.toolbar != nil }?.contentView?.fittingSize ?? .zero
        check(need.width > 0 && need.width <= 1320 && need.height <= 820, "ephemeris: planner fits a 1320 x 820 window (needs \(Int(need.width)) x \(Int(need.height)))")
        // lines over the disc
        e.orientation = "axis"; e.discZoom = 1
        e.momentTask?.cancel(); e.discZoomTask?.cancel()
        await e.loadDisc()
        let o = e.disc?.overlays
        check(o?.axis.ends.count == 2 && (o?.orbits.count ?? 0) == 8 && (o?.gridLabels.count ?? 0) > 4,
              "ephemeris: axis, grid labels and orbits (\(o?.orbits.count ?? 0) orbits, \(o?.gridLabels.count ?? 0) labels)")
        await e.loadStars()
        check(e.stars.count > 4500 && e.stars.contains { $0.name == "Sirius" && $0.mag < -1 }, "ephemeris: \(e.stars.count) stars")
        // Sirius culminates in the south at 90 - 50 - 16.7 deg from 50 N
        let s = WholeSkyMap.altaz(ra: 101.29 * .pi / 180, dec: -16.72 * .pi / 180, lst: 101.29 * .pi / 180, lat: 50 * .pi / 180)
        check(abs(s.0 * 180 / .pi - 23.28) < 0.01 && abs(abs(s.1) * 180 / .pi - 180) < 0.01, "ephemeris: stars on the sky map")
        // far out the same picture serves: nothing is drawn again
        let key = e.discKey
        e.discZoom = 0.25; e.discZoomTask?.cancel(); await e.loadDisc()
        let small = e.discKey
        e.discZoom = 0.002; e.discZoomTask?.cancel(); await e.loadDisc()
        check(key != small && e.discKey == small && !e.liveShown, "ephemeris: zoomed out to the stars without a new picture")
        e.discZoom = 1; e.discZoomTask?.cancel(); await e.loadDisc()
        // Play
        let range = e.playRange
        e.cursor = range?.0 ?? e.cursor
        let a = e.cursor
        e.togglePlay()
        try? await Task.sleep(for: .milliseconds(600))
        check(e.playing && e.cursor > a, "ephemeris: Play moves the moment (\(Int(e.cursor.timeIntervalSince(a) / 60)) min in 0.6 s)")
        e.moveCursor(minutes: 5)
        let b = e.cursor
        try? await Task.sleep(for: .milliseconds(200))
        check(!e.playing && e.cursor == b, "ephemeris: moving the moment stops Play")
        // Save picture
        let png = try? await e.pictureData(size: 400)
        let rep = png.flatMap { NSBitmapImageRep(data: $0) }
        check(rep?.pixelsWide == 400 && rep?.pixelsHigh == 428 && e.pictureCaption.hasPrefix("Saturn · 2026-12-2"),
              "ephemeris: picture to save (\(rep?.pixelsWide ?? 0) x \(rep?.pixelsHigh ?? 0), \(e.pictureCaption))")
        // Coming nights: 45 rows, a click opens the night with the same numbers
        e.night = utc("2026-03-01T00:00:00")
        e.planet = "jupiter"
        await e.loadNight(force: true)
        e.mode = "nights"
        await e.loadAhead(force: true)
        let rows = e.ahead?.rows ?? []
        check(rows.count == 45 && rows.first?.night == "2026-03-01" && (1...3).contains(rows.filter(\.star).count) && !e.aheadEvents.isEmpty,
              "ephemeris: 45 coming nights, \(rows.filter(\.star).count) starred, events on \(e.aheadEvents.count) (\(e.aheadError ?? "ok"))")
        let had = e.aheadKey
        await e.loadAhead()
        check(e.aheadKey == had, "ephemeris: the list is not made again")
        if rows.count == 45 {
            await e.open(rows[10])
            check(e.mode == "planner" && e.nightString == rows[10].night && e.plan?.best?.time == rows[10].bestTime
                  && e.plan?.observableMinutes == rows[10].observableMinutes, "ephemeris: a row opens its night (\(e.nightString))")
        }
        e.mode = "planets"
        await e.loadAhead(force: true)
        check(e.ahead?.rows.map(\.planet) == e.planets, "ephemeris: every planet on one night (\(e.ahead?.rows.count ?? 0))")
        if let mars = e.ahead?.rows.first(where: { $0.planet == "mars" }) {
            await e.open(mars)
            check(e.planet == "mars" && e.plan?.planet == "mars" && e.moment?.facts?.mars != nil && e.nightString == mars.night,
                  "ephemeris: a planet opens on the same night (Ls \(e.moment?.facts?.mars?.lsDeg ?? -1)°)")
        }
    }
}

extension TabTests {
    /// A new user (the release self-test runs with an empty HOME): no equipment is assumed, the setup
    /// menu asks for it, and a scope + camera + setup made in the store (as Settings does) work.
    static func firstRun(_ app: AppModel, _ folder: String) async {
        let eq = app.equipment
        await eq.load()
        guard eq.state?.saved == false else {
            check(true, "first run: equipment already saved here (not a clean environment)")
            return
        }
        check(eq.state?.configured == false && eq.setups.isEmpty && eq.state?.optics.isEmpty == true,
              "first run: no equipment assumed (\(eq.setups.map(\.name)))")
        check(!AppModel.automated || !app.showWelcome, "first run: Getting Started not shown in self-tests")
        eq.scopes = [EqScope(name: "8in CC", apertureMm: 203, focalMm: 2436, kind: "classical-cassegrain", obstruction: 0.34)]
        eq.cameras = [EqCamera(name: "ASI462MC", pixelUm: 2.9, widthPx: 1936, heightPx: 1096, colour: "RGGB", bitDepth: 12)]
        eq.setups = [EqSetup(name: "My setup", scope: "8in CC", camera: "ASI462MC", barlow: 1.5, adc: true)]
        eq.active = "My setup"
        await eq.save()
        let o = eq.state?.optics["My setup"]
        check(eq.error == nil && eq.state?.saved == true && eq.state?.configured == true
              && abs((o?.arcsecPerPx ?? 0) - 0.1637) < 0.0005,
              "first run: equipment set up and saved (\(eq.error ?? o.map { String(format: "%.4f\"/px", $0.arcsecPerPx) } ?? "no optics"))")
    }

    /// Settings -> Equipment: the active setup and its optics; bad sets are refused, nothing is saved.
    static func equipment(_ app: AppModel, _ folder: String) async {
        let eq = app.equipment
        await eq.load()
        let o = eq.state.flatMap { $0.optics[$0.active] }
        check(o != nil && abs((o?.arcsecPerPx ?? 0) - 0.1637) < 0.0005 && o?.adc == true,
              "equipment: active setup optics (\(o.map { String(format: "%.4f\"/px, f/%.1f", $0.arcsecPerPx, $0.fRatio) } ?? "none"))")
        check((eq.planets?.planets.count ?? 0) == 7, "equipment: planet sizes now (\(eq.planets?.planets.count ?? 0))")
        let saved = eq.state?.saved ?? false
        eq.cameras[0].pixelUm = 0.01
        check(eq.dirty, "equipment: edit marks unsaved")
        await eq.save()
        check(eq.error?.contains("pixel size") == true, "equipment: bad camera refused (\(eq.error ?? "no error"))")
        eq.revert()
        check(!eq.dirty && (eq.state?.saved ?? false) == saved, "equipment: revert, nothing written")
        eq.error = nil
        await cameraCatalog(eq)
    }

    /// Settings -> Cameras: add from the catalog or from a connected camera (exact SDK values); a saved camera
    /// whose connected twin reports other values is flagged. Nothing is saved.
    static func cameraCatalog(_ eq: EquipmentStore) async {
        await eq.loadCatalog()
        let cat = eq.catalog
        check((cat?.cameras.count ?? 0) >= 50 && cat?.brands == ["ZWO", "Player One", "QHY", "SVBONY", "Altair"],
              "equipment: camera catalog (\(cat?.cameras.count ?? 0) cameras, \(cat?.brands.joined(separator: ", ") ?? "none"))")
        if let pick = cat?.cameras.first(where: { $0.name == "ZWO ASI585MC" }) {
            let i = eq.addCamera(pick.camera)
            let c = eq.cameras[i]
            check(c.brand == "ZWO" && c.model == "ASI585MC" && c.pixelUm == 2.9 && c.widthPx == 3840 && eq.dirty,
                  "equipment: camera added from the catalog (\(c.name), \(c.pixelUm) µm, \(c.widthPx) × \(c.heightPx))")
        } else { check(false, "equipment: ZWO ASI585MC in the catalog") }
        let sim = SimCamera(scene: .planet).info
        let fromSDK = EqCamera(connected: sim)
        check(fromSDK.pixelUm == sim.pixelUm && fromSDK.widthPx == sim.maxWidth && fromSDK.colour == "RGGB" && fromSDK.model == "ASI462MC",
              "equipment: camera taken from the connected camera's SDK values (\(fromSDK.name))")
        let plugged = CameraInfo(id: "zwo:9", vendor: .zwo, model: "ASI462MC", name: "ZWO ASI462MC", maxWidth: 1944, maxHeight: 1096,
                                 bayer: "RGGB", pixelUm: 2.9, bitDepth: 12, bins: [1], usb3: true, raw16: true)
        let saved = EqCamera(name: "My 462", pixelUm: 2.9, widthPx: 1936, heightPx: 1096, colour: "RGGB", bitDepth: 12, brand: "ZWO", model: "ZWO ASI462MC")
        var same = saved; same.widthPx = 1944
        check(saved.differs(from: [plugged])?.contains("1944") == true && same.differs(from: [plugged]) == nil,
              "equipment: a saved camera that differs from the connected one is flagged (\(saved.differs(from: [plugged]) ?? "no note"))")
        eq.revert()
    }

    static func night(_ app: AppModel, _ folder: String) async {
        let n = app.night
        await n.loadPresets()
        check(n.presets.contains { $0.name == "recommended" }, "night: presets incl. recommended")
        n.preset = "single-mid"
        n.outputs = "preview"
        n.add(folder)
        await SelfTest.waitFor(30) { !n.groups.isEmpty }
        // the session holds a Jupiter night and the synthetic Venus UV + IR night
        let planets = Set(n.groups.map { $0.planet.lowercased() })
        check(planets == ["jupiter", "venus"] && n.groups.count == 2,
              "night: stack groups found (\(n.groups.map { "\($0.planet) \($0.frames)" }.joined(separator: ", ")))")
        await n.run(dryRun: true)
        check(n.job?.finished == "done" && n.log.contains { $0.kind == "plan" }, "night: dry run lists the plan")
        await n.run()
        check(n.job?.finished == "done", "night: single-mid run (\(n.job?.text ?? ""))")
        check(n.log.contains { $0.kind == "group-done" }, "night: group-done in the streamed log")
        check(!n.nights.isEmpty, "night: reveal target known")
        check(n.summary != nil, "night: summary contact sheet shown")
    }
}

extension TabTests {
    static var decisionsLog: URL {
        let env = ProcessInfo.processInfo.environment
        let dir = env["DEROT_SUPPORT_DIR"].map { URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath) }
            // Python's Path.home() follows $HOME (the clean-env self-test sets it); NSHomeDirectory() does not
            ?? URL(fileURLWithPath: env["HOME"] ?? NSHomeDirectory()).appendingPathComponent("Library/Application Support/AlachAstroSoft")
        return dir.appendingPathComponent("decisions.jsonl")
    }

    static func logKinds() -> [String] {
        guard let text = try? String(contentsOf: decisionsLog, encoding: .utf8) else { return [] }
        return text.split(separator: "\n").compactMap {
            (try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any])?["kind"] as? String
        }
    }

    static func derotate(_ app: AppModel, _ folder: String) async {
        let d = app.derotate
        let before = logKinds().count
        await d.open(folder)
        check(d.frames.count > 1 && !d.system.isEmpty, "derotate: \(d.frames.count) frames, system \(d.system)")
        await SelfTest.waitFor(10) { d.image != nil }
        check(d.image != nil && d.limb != nil, "derotate: frame preview with outline")
        await SelfTest.waitFor(240) { d.analysis != nil || d.analysisNote.hasPrefix("No analysis") }
        check(d.analysis?.card != nil, "derotate: session analysis + recommendation (\(d.analysisNote))")
        check((d.analysis?.points.count ?? 0) > 0, "derotate: chart points")
        await d.applyRecommended(save: true)
        check(d.refFraction >= 0 && d.refFraction <= 1 && d.status.hasPrefix("Recommendation applied"), "derotate: Apply")
        let tag = d.frames.last!.tag
        let was = d.frames.last!.selected
        await d.toggle(tag)
        check(d.frames.last!.selected != was, "derotate: tick toggles a frame")
        await d.toggle(tag)
        await d.autoSelect()
        d.windowMin = 6
        await d.run("preview")
        check(!d.resultKinds.isEmpty && d.image != nil, "derotate: preview job (\(d.status.prefix(40)))")
        await d.run("save")
        check(d.canRate, "derotate: save image enables rating")
        await d.rate(4)
        check(d.status.contains("4/5"), "derotate: rating saved")
        try? await Task.sleep(for: .seconds(1.5))  // the window log is debounced
        let kinds = logKinds().dropFirst(before)
        check(kinds.contains("toggle") && kinds.contains("final") && kinds.contains("rating") && kinds.contains("window"),
              "derotate: decisions logged (\(kinds.joined(separator: ",")))")
        d.edges = true
        try? await Task.sleep(for: .milliseconds(300))
        await SelfTest.waitFor(10) { d.image != nil }
        check(d.image != nil && d.error == nil, "derotate: RGB edges view")
        d.edges = false
        d.batchSize = 3; d.batchStep = 2
        await d.run("rolling")
        check(d.job?.finished == "done" || d.status.contains("rolling images"), "derotate: save rolling (\(d.status.prefix(60)))")
        let rawDir = d.rollingDirs.first ?? ""
        let rolled = (try? FileManager.default.contentsOfDirectory(atPath: rawDir)) ?? []
        check((rawDir.hasSuffix("/raw") || rawDir.hasSuffix("/conv")) && rolled.filter { $0.hasSuffix(".tif") }.count == 2
              && !rolled.contains { $0.contains("_proc") || $0.hasSuffix(".png") },
              "derotate: rolling saved unprocessed into raw/ or conv/ (\(rolled.count) files)")
        check(d.outcomeFolder == rawDir && d.outcomeGen > 0, "derotate: result handed to Process (\(d.outcomeFolder ?? "none"))")
        // planet map of the night (the Maps view, on Derotate's store)
        app.select(.maps)
        d.mapRes = 1.0
        d.mapProj = ["cyl", "north"]
        await d.makeMap()
        let mapFiles = (try? FileManager.default.contentsOfDirectory(atPath: d.mapOutDir ?? "")) ?? []
        check(Set(d.mapPreviews.keys) == ["cyl", "north"] && d.mapCoverage != nil
              && mapFiles.filter { $0.hasSuffix(".tif") }.count == 2 && mapFiles.contains { $0.hasSuffix(".map.json") },
              "derotate: map written (\(mapFiles.count) files; \(d.mapStatus))")
        check(d.mapOnStage == "cyl" && d.mapImage != nil && d.mapImageSize.width == 2 * d.mapImageSize.height,
              "maps: cylindrical map on the stage (\(Int(d.mapImageSize.width))x\(Int(d.mapImageSize.height)))")
        d.showMap("north")
        check(d.mapOnStage == "north" && d.mapImageSize.width == d.mapImageSize.height, "maps: polar view on the stage")
        // sessions table of the map (what Copy sessions table puts on the clipboard)
        if let tif = d.mapTif {
            let t: SessionsTableDTO? = try? await d.service.postJSON("api/map/sessions", ["map": .string(tif), "link": .string("")])
            check((t?.nights ?? 0) >= 1 && (t?.html.contains("<table") ?? false) && (t?.files.count ?? 0) == 4,
                  "derotate: sessions table (\(t?.title ?? "none"))")
        }
        // combine nights: the scan finds this night (UserDefaults restored afterwards)
        let savedRoots = d.combine.roots, savedPlanet = d.combine.planet
        d.combine.roots = [URL(fileURLWithPath: d.folder ?? "").deletingLastPathComponent().path]
        d.combine.planet = "jupiter"   // the session also holds a Venus night (venus/)
        await d.combine.findNights()
        check(!d.combine.nights.isEmpty && !d.combine.picked.isEmpty && d.combine.coveragePct > 0,
              "derotate: combine nights scan (\(d.combine.status.prefix(80))\(d.combine.error ?? ""))")
        d.combine.roots = savedRoots
        d.combine.planet = savedPlanet
        // 3D globe and its turn animation
        await d.showGlobe()
        let gi = d.globe.info
        check(d.mapOnStage == "globe" && gi != nil && FileManager.default.fileExists(atPath: gi?.texture ?? "")
              && abs(d.globe.cm - (gi?.cm ?? -1)) < 1e-6,
              "derotate: globe on the stage (CM \(gi.map { String(format: "%.1f", $0.cm) } ?? "none"), texture written)")
        check(gi?.rings == nil && !d.globe.hasRings && d.mapPreviews["rings"] == nil && d.mapRingsTif == nil,
              "derotate: no rings or Rings switch for a Jupiter map")
        if let gi {   // a Saturn-like map with a ring map: Rings switch, view widened to the rings
            let js = """
                {"map":"\(gi.map)","texture":"\(gi.texture)","planet":"saturn","system":"III","lon_increasing":"left",
                 "lat_top":90,"east_positive":false,"flattening":0.098,"de":-6.5,"cm":10,"pole_pa":0,"cm_rate":1,
                 "rings":{"texture":"\(gi.texture)","r_min":1.1,"r_max":2.4,"inner":1.24,"outer":2.27,"extent":2.32}}
                """
            let dec = JSONDecoder(); dec.keyDecodingStrategy = .convertFromSnakeCase
            if let si = try? dec.decode(GlobeInfo.self, from: Data(js.utf8)) {
                let sm = GlobeModel()
                sm.load(si)
                let wide = sm.cameraNode.camera?.orthographicScale ?? 0
                sm.showRings = false
                let narrow = sm.cameraNode.camera?.orthographicScale ?? 0
                check(sm.hasRings && abs(wide - 1.12 * 2.32) < 1e-6 && abs(narrow - 1.12) < 1e-6,
                      "derotate: Saturn globe has the Rings switch (view \(String(format: "%.2f", wide)) -> \(String(format: "%.2f", narrow)) without rings)")
                sm.zoom(by: 2)
                sm.showRings = true
                check(sm.zoom == 2 && abs((sm.cameraNode.camera?.orthographicScale ?? 0) - 1.12 * 2.32 / 2) < 1e-6,
                      "derotate: globe zoom kept when the rings are switched on")
            } else { check(false, "derotate: Saturn globe info with rings decodes") }
        }
        let cm0 = d.globe.cm
        d.globe.drag(dx: 40, dy: 0)
        check(abs(d.globe.cm - cm0) > 5, "derotate: dragging turns the globe (\(String(format: "%.1f", cm0)) -> \(String(format: "%.1f", d.globe.cm)))")
        // globe zoom: preview only, at the pointer, 0.5x..8x of the fitted view, kept while it turns, ⌘0 resets
        let g = d.globe, fitted = g.fittedScale
        g.zoom(by: 2, at: CGPoint(x: 500, y: 300), in: CGSize(width: 800, height: 600))
        check(abs((g.cameraNode.camera?.orthographicScale ?? 0) - fitted / 2) < 1e-9 && g.pan != .zero,
              "derotate: globe zooms in at the pointer (view \(String(format: "%.2f", fitted)) -> \(String(format: "%.2f", g.cameraNode.camera?.orthographicScale ?? 0)))")
        g.zoom(by: 100)
        let panMax = g.pan
        g.zoom(by: 1.25, at: CGPoint(x: 10, y: 10), in: CGSize(width: 800, height: 600))
        g.drag(dx: 30, dy: 0)
        check(g.zoom == GlobeModel.maxZoom && !g.canZoomIn && g.pan == panMax
              && abs((g.cameraNode.camera?.orthographicScale ?? 0) - fitted / 8) < 1e-9,
              "derotate: globe zoom stops at 8x (zoom-in button off) and stays while turning")
        g.zoom(by: 1e-3)
        check(g.zoom == GlobeModel.minZoom && !g.canZoomOut && g.pan == .zero
              && abs((g.cameraNode.camera?.orthographicScale ?? 0) - fitted / 0.5) < 1e-9,
              "derotate: globe zoom out stops at 0.5x of the fitted view")
        g.zoom(by: 3)
        g.resetZoom()   // ⌘0
        check(g.zoom == 1 && g.pan == .zero && abs((g.cameraNode.camera?.orthographicScale ?? 0) - fitted) < 1e-9,
              "derotate: ⌘0 resets the globe to the fitted view")
        d.globe.resetToNight()
        d.globeFrames = 12; d.globeSize = 400; d.globeFormats = ["webp", "mp4"]
        await d.exportGlobe()
        let gfiles = d.globeFiles
        check(gfiles.count == 3 && gfiles.allSatisfy { FileManager.default.fileExists(atPath: $0) }
              && gfiles.contains { $0.hasSuffix(".mp4") } && gfiles.contains { $0.hasSuffix("_globe.png") },
              "derotate: globe turn animation exported (\(d.globeStatus))")
        func fileSize(_ p: String?) -> Int {
            guard let p else { return 0 }
            return (try? FileManager.default.attributesOfItem(atPath: p)[.size] as? Int) ?? 0
        }
        let lossy = fileSize(gfiles.first { $0.hasSuffix(".webp") })
        d.globeWebPQuality = 101; d.globeFormats = ["webp"]
        await d.exportGlobe()
        let lossless = fileSize(d.globeFiles.first { $0.hasSuffix(".webp") })
        d.globeWebPQuality = 90
        check(lossy > 0 && lossless > 2 * lossy,
              "derotate: WebP quality 90 is smaller than lossless (\(lossy / 1024) KB vs \(lossless / 1024) KB)")
        d.showMap("cyl")
        check(d.mapOnStage == "cyl" && !d.globe.spinning, "derotate: back from the globe to the map")
        // process the map in the Process tab; the stage and the globe then use the processed map
        let pm = app.process
        await pm.loadMeta()
        let recipe0 = pm.recipe, defaults0 = pm.defaults
        await pm.openImage(d.mapTif ?? "")
        await SelfTest.waitFor(30) { pm.result != nil && !pm.rendering }
        check(pm.info?.map == true && Set(pm.info?.skipSteps ?? []) == ["background", "moons", "frame"] && pm.result != nil,
              "process: a map opens in map mode (no Background & glow, no moons, no frame)")
        pm.setEnabled("wavelets", true)
        pm.edit(ProcKey(step: "wavelets", field: "gains", index: 1, part: 0), 2.0, dragging: false)
        await pm.saveImage()
        check(pm.status.contains("_proc.tif") && pm.error == nil, "process: map saved (\(pm.status))")
        pm.recipe = recipe0; pm.defaults = defaults0   // the Process checks start neutral
        d.mapUseProcessed = true
        await d.refreshMapVersion()
        check(d.mapHasProcessed && (d.mapShown ?? "").hasSuffix("_proc.tif") && d.mapPreviews["north"]?.hasSuffix("_proc_north.png") == true,
              "derotate: processed map on the stage, polar views remade (\(URL(fileURLWithPath: d.mapShown ?? "").lastPathComponent))")
        await d.showGlobe()
        check((d.globe.info?.map ?? "").hasSuffix("_proc.tif"), "derotate: globe from the processed map")
        d.mapUseProcessed = false
        await d.refreshMapVersion()
        await d.showGlobe()
        check(d.mapShown == d.mapTif && d.globe.info?.map == d.mapTif, "derotate: Processed map off shows the original")
        d.showMap("cyl")
    }
}

extension TabTests {
    /// Simulation tab: loads the previous step's outcome, a simulation arrives whose limb outline is
    /// the measurement's ellipse, options re-render (and come back from the cache), a revisit sends nothing.
    static func simulation(_ app: AppModel, _ folder: String) async {
        let s = app.simulation
        await waitFor(60) { s.shown != nil }
        check(!s.files.isEmpty && s.shown != nil, "simulation: opens the previous step's outcome (\(s.files.count) images, \(s.status))")
        guard let r = s.shown?.reply, case .object(let m)? = s.sources?.measurement,
              let cx = m["center_x"]?.double, let cy = m["center_y"]?.double,
              let req = m["eq_radius_px"]?.double, let f = m["apparent_flattening"]?.double else {
            check(false, "simulation: a simulation with its measurement (\(s.error ?? ""))"); return
        }
        check(r.match != nil, "simulation: match score \(r.match.map { String(format: "%.3f", $0) } ?? "none")")
        // every limb point lies on the measured ellipse: between the polar and the equatorial radius
        let d = (r.outlines.limb.first ?? []).map { hypot($0[0] - cx, $0[1] - cy) }
        let rp = req * (1 - f)
        check(d.count > 100 && d.allSatisfy { $0 > rp - 0.5 && $0 < req + 0.5 },
              String(format: "simulation: limb outline on the measured ellipse (%.2f-%.2f px, R %.2f)", d.min() ?? 0, d.max() ?? 0, req))
        check(r.width == Int(s.camera.imageSize.width) && s.shown?.image.size.width == CGFloat(r.width),
              "simulation: image and simulation at the image's size (\(r.width) x \(r.height))")
        // an option re-renders; switching it back comes from the store's cache without a request
        // (first let the render for the fitted zoom settle: a zoom past 150 % renders 2x finer)
        try? await Task.sleep(for: .milliseconds(500))
        await waitFor(30) { !s.rendering }
        let key = s.shown?.reply.cacheKey ?? r.cacheKey
        s.moons = !s.moons
        await waitFor(30) { s.shown?.reply.cacheKey != key && !s.rendering }
        check(s.shown?.reply.cacheKey != key, "simulation: an option change renders again")
        let n = s.requests
        s.moons = !s.moons
        await waitFor(5) { s.shown?.reply.cacheKey == key }
        check(s.shown?.reply.cacheKey == key && s.requests == n, "simulation: back to the earlier options from the cache (no request)")
        s.showOutlines = true
        // a revisit with nothing new sends no request
        let before = s.requests
        app.select(.process)
        try? await Task.sleep(for: .milliseconds(400))
        app.select(.simulation)
        try? await Task.sleep(for: .milliseconds(800))
        check(s.requests == before && s.shown != nil, "simulation: revisit sends no request")
        let refs = s.sources?.refmaps ?? []
        check(s.sources?.refmaps != nil && refs.allSatisfy { $0.available == $0.reason.isEmpty },
              "simulation: reference-map catalogue listed (\(refs.count) for this planet, \(refs.filter(\.available).count) downloadable)")
        // compare modes change only what is drawn: no request
        let n0 = s.requests
        s.mode = "blink"
        s.blinkSecs = 0.2
        let up = s.blinkSim
        await waitFor(3) { s.blinkSim != up }
        check(s.blinkSim != up, "simulation: blink alternates the pictures")
        s.mode = "swipe"
        let mid = s.fitRect.map { Double($0.midX) } ?? -1
        check(abs(s.dividerAt - mid) < 1e-6, "simulation: swipe divider through the planet's centre")
        s.moveDivider(by: 12.5)
        check(abs(s.dividerAt - mid - 12.5) < 1e-6, "simulation: swipe divider moves")
        s.dividerHorizontal = true
        s.divider = nil
        check(abs(s.dividerAt - (s.fitRect.map { Double($0.midY) } ?? -1)) < 1e-6, "simulation: horizontal divider")
        s.dividerHorizontal = false
        s.mode = "overlay"
        s.blend = 0.5
        try? await Task.sleep(for: .milliseconds(300))
        check(s.requests == n0 && s.error == nil, "simulation: blink, swipe and overlay send no request")
        s.blend = 0
        s.mode = "side"
        check(s.shown?.reply.outlines.lon0 != nil, "simulation: longitude 0 outline sent (\(s.shown?.reply.outlines.lon0?.count ?? 0) lines)")
        // zoomed in: a finer simulation, same outlines in image px
        let w0 = s.shown?.reply.width ?? 0
        let z0 = s.camera.scale
        s.camera.zoom(by: 2.0 / max(z0, 0.05))   // as if zoomed in to 200 % (the stage passes zoom changes on)
        await waitFor(30) { (s.shown?.sim.size.width ?? 0) >= CGFloat(2 * w0) && !s.rendering }
        check(s.renderScale == 2 && s.shown?.sim.size.width == CGFloat(2 * w0) && s.shown?.reply.width == w0,
              "simulation: zoomed in renders 2x finer (\(Int(s.shown?.sim.size.width ?? 0)) px for a \(w0) px image, scale \(s.renderScale), \(s.shown?.sim.representations.first?.pixelsWide ?? 0) px wide)")
        s.camera.zoom(by: z0 / max(s.camera.scale, 0.05))
        await waitFor(10) { s.shown?.sim.size.width == CGFloat(w0) }
        // Fit to image turns the map (or says there is no map to turn); Reset goes back to 0
        let hasMap = s.shown?.reply.facts["texture"]?.string != nil
        await s.fitOffset()
        check(hasMap ? (s.offsetNote != nil && s.error == nil) : s.error != nil,
              "simulation: fit to image \(hasMap ? (s.offsetNote ?? "-") : "refused without a map (\(s.error ?? "-"))")")
        s.error = nil
        s.lonOffset = 0
        await waitFor(30) { !s.rendering }
        // Save pictures: the chosen comparison pictures + the simulation and its settings
        s.saveOutlinesOn = "image"
        s.saveKinds = ["side", "overlay"]
        await s.save()
        let out = URL(fileURLWithPath: s.path ?? "").deletingLastPathComponent().appendingPathComponent("simulated")
        let names = (try? FileManager.default.contentsOfDirectory(atPath: out.path)) ?? []
        check(names.contains { $0.hasSuffix("_compare_side.png") } && names.contains { $0.hasSuffix("_compare_overlay.png") }
              && names.contains { $0.hasSuffix(".sim.json") } && !names.contains { $0.contains("_compare_blink") },
              "simulation: Save pictures writes the chosen pictures (\(s.status))")
    }

    /// Process → Finish: tone, curve, colours, before/after, frame outline and framed view, presets.
    static func finish(_ p: ProcessStore) async {
        func settle() async {
            try? await Task.sleep(for: .milliseconds(100))
            await SelfTest.waitFor(30) { !p.renderDue && !p.rendering && !p.autoing }
        }
        let gamma = p.recipe["levels"]
        p.setEnabled("finish_tone", true)
        await settle()
        let before = p.result
        p.edit(ProcKey(step: "finish_tone", field: "shadows", index: nil, part: 0), 0.8, dragging: true)
        p.moveCurvePoint(3, x: 0.75, y: 0.85, dragging: true)
        p.moveCurvePoint(0, x: 0.9, y: 0.5, dragging: false)
        check(p.curve.y[0] == 0 && p.curve.x[0] < p.curve.x[1] && !p.curveIsStraight, "finish: curve points stay in order, black stays black")
        await settle()
        check(p.result !== before && p.histogramBefore?.l.count == 128 && p.error == nil, "finish: tone and curve render (\(p.error ?? p.status))")
        check(abs(pchip([0, 0.25, 0.5, 0.75, 1], [0, 0.18, 0.5, 0.84, 1], at: 0.4) - 0.362) < 0.0002, "finish: the drawn curve is the service's")
        p.beforeFinish = true
        await settle()
        let off = p.result
        p.beforeFinish = false
        await settle()
        check(off != nil && off !== p.result, "finish: before / after")
        await p.finishPreset("save", "Self-test")
        p.straightCurve()
        p.edit(ProcKey(step: "finish_tone", field: "shadows", index: nil, part: 0), 0, dragging: false)
        await p.finishPreset("load", "Self-test")
        check(p.recipe["finish_tone"]?["shadows"]?.double == 0.8 && p.recipe["levels"] == gamma, "finish: preset brings back this tab's settings only")
        await p.finishPreset("remove", "Self-test")
        check(!p.finishPresets.contains("Self-test"), "finish: preset removed")
        p.setEnabled("frame", true)
        p.setChoice("frame", "crop", "4:3")
        await settle()
        let f = p.frameInfo
        check(f?.outline.count == 4 && !p.framedOnStage && p.camera.imageSize.width == CGFloat(p.info?.width ?? 0),
              "finish: crop outline on the whole picture (\(f?.width ?? 0) x \(f?.height ?? 0))")
        p.showFramed = true
        await settle()
        check(p.framedOnStage && p.camera.imageSize == CGSize(width: f?.width ?? 0, height: f?.height ?? 0) && p.fitRect == nil,
              "finish: framed picture on the stage")
        p.showOriginal = true
        check(!p.framedOnStage && !p.showFramed, "finish: the original is shown whole")
        p.showOriginal = false
        await settle()
        let png = FileManager.default.temporaryDirectory.appendingPathComponent("derot-selftest-framed.png").path
        await p.export(to: png)
        let rep = NSImageRep(contentsOfFile: png)
        check(rep?.pixelsWide == f?.width && rep?.pixelsHigh == f?.height, "finish: export is framed (\(rep?.pixelsWide ?? 0) px)")
        try? FileManager.default.removeItem(atPath: png)
        await p.autoAll()
        check(p.finishOn && p.recipe["frame"]?["crop"]?.string == "4:3", "finish: Auto leaves it alone")
        if let m = p.meta?.macros?.first(where: { $0.key == "sharpen" }) {
            p.setMacro(m, 1.5, dragging: false)
            await settle()
            check(p.finishOn && p.macro(m) == 1.5 && p.recipe["frame"]?["crop"]?.string == "4:3", "finish: so do the simple sliders")
            p.resetMacros()
        }
        for k in p.finishSteps { p.setEnabled(k, false) }
        await settle()
        check(p.frameInfo == nil && p.error == nil, "finish: off again")
    }

    static func process(_ app: AppModel, _ folder: String) async {
        let p = app.process
        await p.loadMeta()
        let steps = p.meta?.steps ?? []
        check(steps.count == 15 && steps.prefix(2).map(\.key) == ["background", "rgb_balance"] && steps.last?.title == "Frame",
              "process: \(steps.count) steps (Background & glow, RGB balance … Frame)")
        check(!steps.isEmpty && steps.allSatisfy { !$0.hint.isEmpty && $0.controls.allSatisfy { !$0.hint.isEmpty } },
              "process: hints on every step and control")
        let allRows = (p.meta?.steps ?? []).flatMap(rows)
        let labelsDistinct = (p.meta?.steps ?? []).allSatisfy { st in Set(rows(st).map(\.label)).count == rows(st).count }
        check(Set(allRows.map(\.id)).count == allRows.count && labelsDistinct,
              "process: \(allRows.count) distinct slider rows")
        let derotated = folder + "/derotated"
        await p.openFolder(FileManager.default.fileExists(atPath: derotated) ? derotated : folder)
        await SelfTest.waitFor(60) { p.result != nil && !p.rendering }
        check(p.result != nil && !p.files.isEmpty, "process: open folder renders (\(p.files.count) images)")
        let anyAuto = steps.contains { p.recipe[$0.key]?["auto"]?.bool == true }
        let anyOn = steps.contains { p.recipe[$0.key]?["enabled"]?.bool == true }
        let gains = p.recipe["wavelets"]?["gains"]
        check(!anyAuto && !anyOn && gains == .array(Array(repeating: .number(1), count: 6)) && p.status.hasSuffix("ready"),
              "process: opens neutral (all off, no Auto, gains 1) (\(p.status))")
        await p.autoAll()
        check(p.autoSteps.count == 11 && p.autoSteps.allSatisfy { p.recipe[$0.key]?["auto"]?.bool == true } && !p.finishOn && p.recipe == p.defaults,
              "process: Auto all on demand (every step auto, values resolved)")
        await SelfTest.waitFor(10) { p.histogram != nil }
        check(p.histogram?.l.count == 256 && p.histogram?.r?.count == 256, "process: histogram of the render")
        p.showOriginal = true
        await SelfTest.waitFor(10) { p.original != nil }
        try? await Task.sleep(for: .milliseconds(300))
        let ho = p.histogram
        p.showOriginal = false
        try? await Task.sleep(for: .milliseconds(300))
        check(ho != nil && ho?.l != p.histogram?.l, "process: histogram follows Show original")
        let k = ProcKey(step: "levels", field: "gamma", index: nil, part: 0)
        let d = p.defaultValue(k)
        let before = p.result
        p.edit(k, 1.6, dragging: true)
        check(p.recipe["levels"]?["auto"]?.bool == false, "process: an edit makes the step manual")
        await SelfTest.waitFor(30) { p.result !== before && !p.rendering }
        p.scheduleRender(dragging: false)
        try? await Task.sleep(for: .milliseconds(400))
        await SelfTest.waitFor(30) { !p.rendering && p.status.hasSuffix("ready") }
        check(p.result !== before && p.status.hasSuffix("ready"), "process: live preview (scaled while dragging, full on release)")
        p.reset(k)
        check(p.value(k) == d, "process: reset to the auto default")
        p.setAuto("levels", true)
        try? await Task.sleep(for: .milliseconds(100))
        await SelfTest.waitFor(30) { !p.autoing && !p.rendering }
        check(p.recipe["levels"]?["auto"]?.bool == true, "process: Auto on one step")
        p.showOriginal = true
        await SelfTest.waitFor(10) { p.original != nil }
        check(p.original != nil, "process: show original")
        p.showOriginal = false
        await p.useBuiltin("gentle")
        check(p.recipe["deconv"]?["enabled"]?.bool == false, "process: built-in recipe")
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("derot-selftest-recipe.json").path
        _ = try? await app.service.postData("api/process/recipe/save", ["file": .string(tmp), "recipe": p.recipe])
        await p.useBuiltin("auto")
        await p.loadRecipe(tmp)
        check(p.recipe["deconv"]?["enabled"]?.bool == false && p.recipe["name"]?.string == "derot-selftest-recipe", "process: save + load recipe")
        let dec = p.meta?.steps.first { $0.key == "deconv" }
        check(dec?.choices?.map(\.field) == ["method", "psf"], "process: deconvolution method + PSF pickers")
        let den = p.meta?.steps.first { $0.key == "denoise" }
        check(den?.choices?.map(\.field) == ["method", "noise"] && den?.controls.map(\.field) == ["strength", "chroma"],
              "process: denoise method + noise model + colour noise")
        let wav = p.meta?.steps.first { $0.key == "wavelets" }
        check(wav?.choices?.map(\.field) == ["channels", "layers"] && wav?.controls.filter { $0.field == "thresholds" }.count == 6,
              "process: wavelets brightness-only / edge-aware + per-layer denoise")
        p.recipe.setStep("deconv", "enabled", .bool(true))
        p.recipe.setStep("deconv", "psf", .string("moffat"))
        await p.loadPsf()
        check(p.psfInfo?.source == "moffat" && p.psfImage != nil, "process: PSF preview (\(p.psfInfo?.source ?? "none"))")
        p.recipe.setStep("deconv", "psf", .string("auto"))
        await p.saveImage()
        check(p.status.hasPrefix("Saved ") && p.revealable != nil, "process: save image (\(p.status))")
        let pics = FileManager.default.temporaryDirectory.appendingPathComponent("derot-selftest-pictures-\(UUID().uuidString)").path
        try? FileManager.default.createDirectory(atPath: pics, withIntermediateDirectories: true)
        let kept = p.lastSaved
        p.saveFormat = "jpg"; p.saveFolder = pics
        await p.saveImage()
        check((try? FileManager.default.contentsOfDirectory(atPath: pics))?.map { ($0 as NSString).pathExtension } == ["jpg"]
              && p.lastSaved == kept, "process: save as JPEG in a chosen folder (\(p.status))")
        p.saveFormat = "tif,png"; p.saveFolder = nil
        try? FileManager.default.removeItem(atPath: pics)
        let jpg = FileManager.default.temporaryDirectory.appendingPathComponent("derot-selftest-export.jpg").path
        await p.export(to: jpg)
        check(p.revealable == jpg && NSImage(contentsOfFile: jpg) != nil, "process: export as JPEG (\(p.status))")
        try? FileManager.default.removeItem(atPath: jpg)
        p.setEdgeAware(false)
        check(p.choice("wavelets", "layers") == "b3" && !p.edgeAware, "process: edge-aware switch")
        p.setEdgeAware(true)
        await finish(p)
        // one zoom for every image and tab: zoom here, open another image, switch tab
        p.camera.zoom(by: 1.6)
        let z = p.camera.scale
        if let other = p.files.last { await p.openImage(other) }
        check(abs(p.camera.scale - z) < 1e-6, "zoom kept on the next image (\(p.camera.percent) %)")
        app.derotate.camera.syncZoom()
        check(app.derotate.camera.anchor == nil || abs(app.derotate.camera.scale - z) < 1e-6,
              "zoom shared with the other tabs")
        // zoom limits: 1600 % in (2x fit for a tiny image), the smaller of fit/2 and 25 % out;
        // pushing past a limit stops there and moves nothing
        let zc = StageCamera()
        zc.imageSize = CGSize(width: 2000, height: 1500); zc.viewSize = CGSize(width: 1000, height: 750)
        zc.fit()
        zc.zoom(by: 1000, at: CGPoint(x: 300, y: 200))
        let atMax = zc.scale, offMax = zc.offset
        zc.zoom(by: 1.25, at: CGPoint(x: 700, y: 500))
        check(abs(atMax - 16) < 1e-9 && !zc.canZoomIn && zc.canZoomOut && zc.scale == atMax && zc.offset == offMax,
              "zoom stops at 1600 % without moving (\(zc.percent) %, zoom-in button off)")
        zc.zoom(by: 1e-6, at: CGPoint(x: 300, y: 200))
        let offMin = zc.offset
        zc.zoom(by: 0.8)
        check(abs(zc.scale - 0.23) < 1e-9 && !zc.canZoomOut && zc.canZoomIn && zc.offset == offMin,
              "zoom out stops at half the image's fit (\(String(format: "%.1f", zc.scale * 100)) %, below 25 %), zoom-out button off")
        zc.actualSize()
        check(abs(zc.scale - 1) < 1e-9, "100 % lies within the limits")
        zc.imageSize = CGSize(width: 40, height: 40)   // tiny image in a big view: fit beyond 1600 %
        zc.zoom(by: 1000)
        check(abs(zc.scale - 2 * 750.0 / 40 * 0.92) < 1e-6 && zc.minScale == 0.25,
              "tiny image: zoom in to 2x its fit (\(zc.percent) %), out to 25 %")
        p.camera.fitPlanet(p.fitRect)
        check(SharedZoom.scale == nil, "Fit planet: back to fitting every image")
        await p.applyToFolder()
        check(p.status.hasPrefix("Processed "), "process: apply to folder job (\(p.status))")
        // animation: process the rolling series (2 images), then animate it
        if let roll = app.derotate.rollingDirs.first { await p.openFolder(roll) }
        await p.applyToFolder()
        check(p.animFrames == 2, "process: processed rolling images counted for the animation (\(p.animFrames))")
        p.animFps = 5; p.animReverse = true; p.animFormat = "gif"
        await p.makeAnimation()
        check(p.animations.contains { $0.hasSuffix("-5fps-reverse.gif") && FileManager.default.fileExists(atPath: $0) },
              "process: animation with fps + reversed sequence (\(p.status.prefix(60)))")
    }
}

extension TabTests {
    /// Stack tab: the session's two synthetic AVI captures -> analyse -> stack -> Measure picks it up.
    static func stack(_ app: AppModel, _ folder: String) async {
        let s = app.stack
        // the session drives the view: opening a night (or one capture file) must load Stack's list
        // (it never did after the session replaced Stack's own Open: "SER files are not opened")
        let caps = folder + "/captures"
        await app.session.open(caps)
        await SelfTest.waitFor(20) { s.folder == caps && s.captures.count == 2 }
        check(s.folder == caps && s.captures.count == 2, "stack: the session's captures load in the view (\(s.folder ?? "none"))")
        if let one = s.captures.last?.path {
            await app.session.open(one)
            await SelfTest.waitFor(20) { s.selection == one }
            check(app.session.root == caps && s.folder == caps && s.selection == one,
                  "stack: a single capture file opens its folder's session, selected (\(s.selection ?? "none"))")
            check(app.session.ticked(s.captures.map(\.path)) == [one], "stack: only the opened capture is ticked")
            // Process night on a folder of videos only (it was refused: no stack groups yet)
            let n = app.night
            let wasFolders = n.folders, wasPreset = n.preset, wasPost = n.postprocess
            await n.follow(caps, kind: "captures")
            await SelfTest.waitFor(20) { n.captures.count == 2 }
            check(n.captures.count == 2 && n.canRun(ticked: [one]) && !n.canRun(ticked: []), "night: videos alone can be processed")
            n.postprocess = true
            await n.run(ticked: [one])
            check(n.job?.finished == "done" && n.captures.filter(\.stacked).map(\.path) == [one],
                  "night: only the ticked capture is stacked (\(n.job?.text ?? n.error ?? ""))")
            check(n.results.first?.processed.count == 1, "night: one stack ends in a processed picture")
            n.postprocess = wasPost
            n.folders = wasFolders; n.preset = wasPreset
            await n.rescan()
        }
        await s.open(caps)
        check(s.captures.count == 2 && s.image != nil, "stack: two captures listed, best frame shown (\(s.captures.count))")
        await s.run(s.captures.map(\.path), analyseOnly: true)
        check(s.captures.allSatisfy { $0.graded && ($0.curve?.first ?? 0) == 100 }, "stack: analyse grades every capture (\(s.status))")
        await stackFrames(s)
        s.keepMode = .frames; s.keepFrames = 7
        check(s.keepParam == "7", "stack: keep a frame count (\(s.keepParam ?? "rules"))")
        if let p = s.selection { await s.run([p], analyseOnly: false) }
        check(s.selected?.stack?.raw?.contains("/AS_F7/") == true, "stack: frame count -> AS_F7 (\(s.selected?.stack?.raw ?? "none"))")
        s.keepMode = .percent; s.keepPct = 37.5
        check(s.keepParam == "37.5%", "stack: keep any percentage (\(s.keepParam ?? "rules"))")
        if let p = s.selection { await s.run([p], analyseOnly: false) }
        check(s.selected?.stack?.apGrid != nil && s.selected?.stack?.raw?.hasSuffix(".tif") == true
              && s.selected?.stack?.raw?.contains("/AS_P37.5/") == true,
              "stack: stacked 37.5 % with an AP grid -> AS_P37.5 (\(s.selected?.stack?.apGrid?.count ?? 0) APs)")
        s.showStack = true
        await s.loadImage()
        check(s.image != nil && s.outcomeFolder != nil, "stack: stack shown, outcome handed to Measure")
    }
}

extension TabTests {
    /// Stack tab, "All frames": the slider shows the frame asked for, the newest position wins, play and centring.
    static func stackFrames(_ s: StackStore) async {
        let v = s.video
        await s.setShow(.frames)
        await SelfTest.waitFor(10) { v.shown == 0 }
        check(s.show == .frames && v.count == 40 && v.image != nil, "frames: the capture opens at its first frame (\(v.count) frames)")
        check(v.canCentre && v.imageSize.width == CGFloat(v.info?.crop ?? 0), "frames: centred on the planet after Analyse")
        check(v.verdict != nil && v.info?.quality?.count == 40, "frames: quality of the frame shown (\(v.verdict ?? "none"))")
        let first = v.image
        for i in 1...30 { v.show(i) }   // a quick drag
        await SelfTest.waitFor(10) { v.shown == 30 }
        check(v.shown == 30 && v.image !== first, "frames: a drag ends on the frame under the slider (\(v.shown ?? -1))")
        v.step(-1); v.show(999)
        await SelfTest.waitFor(10) { v.shown == 39 }
        check(v.shown == 39, "frames: the slider stops at the last frame")
        let crop = v.imageSize
        v.setCentred(false)
        await SelfTest.waitFor(10) { v.shown == 39 }
        check(v.imageSize == CGSize(width: v.info?.width ?? 0, height: v.info?.height ?? 0), "frames: whole frame when not centred (\(crop) -> \(v.imageSize))")
        v.setCentred(true)
        v.togglePlay()                  // at the end: plays from the start
        await SelfTest.waitFor(10) { !v.playing }
        check(!v.playing && v.index == 39, "frames: plays to the end and stops (\(v.index))")
        if s.captures.count > 1, let other = s.captures.first(where: { $0.path != s.selection })?.path, let was = s.selection {
            await s.select(other)
            await SelfTest.waitFor(10) { v.shown == 0 }
            check(v.path == other && v.shown == 0, "frames: another capture starts at its first frame")
            await s.select(was)
        }
        await s.setShow(.best)
        check(s.show == .best && s.image != nil, "frames: back to the best frame")
        s.showStack = true
    }

    /// Collimate tab on the simulator (hidden random rig): probes -> calibration -> advice -> collimated.
    static func collimate(_ app: AppModel, _ folder: String) async {
        let c = app.collimate
        await c.loadTelescope()
        check(c.telescope?.ready == true && c.telescope?.kind == "classical-cassegrain" && c.telescope?.setup != nil,
              "collimate: profile from the active setup (\(c.telescope?.setup ?? "none"): \(c.telescope?.profile?.title ?? c.telescope?.message ?? ""))")
        await c.openSimulator(seed: 4)
        await SelfTest.waitFor(20) { c.state?.guide.phase == "probe-a" }
        check(c.state?.profile?.kind == "classical-cassegrain" && c.state?.adjusted?.key == "primary" && c.state?.adjusted?.view == "behind"
              && c.state?.guide.text.contains("seen from behind") == true,
              "collimate: Classical Cassegrain primary, turns seen from behind (\(c.state?.adjusted?.diagram ?? "none"))")
        await SelfTest.waitFor(30) { c.state?.guide.phase == "probe-a" && c.image != nil }
        check(c.state?.guide.phase == "probe-a" && c.image != nil && c.state?.last?.ok == true,
              "collimate: simulator frames measured, asks for probe A (\(c.state?.guide.phase ?? "none"))")
        func settle() async {
            let n = c.state?.segments.count ?? 0
            await SelfTest.waitFor(30) { (c.state?.segments.count ?? 0) == n && (c.state?.current?.n ?? 0) >= (c.state?.options.minReadings ?? 3) }
        }
        for _ in 0..<4 where c.state?.response == nil {
            await c.recordProbe()
            await settle()
        }
        check(c.state?.response != nil && c.state?.advice != nil,
              "collimate: two probes calibrate (\(c.state?.response.map { String(format: "%.2f/turn", $0.gain) } ?? "none"))")
        let start = c.state?.current?.magnitude ?? 0
        for _ in 0..<5 where c.state?.advice?.collimated == false {
            await c.applyAdvice()
            await settle()
        }
        let sim = c.state?.simulator
        let truth = sim.map { hypot($0.trueOffX, $0.trueOffY) } ?? 1
        check(c.state?.advice?.collimated == true && truth < 0.03,
              "collimate: advice collimates the simulator (\(String(format: "%.1f%% -> %.1f%%", start * 100, truth * 100)))")
        check((c.state?.history.count ?? 0) > 5, "collimate: convergence history")
        let n = c.state?.segments.count ?? 0
        await c.post("undo")
        check(c.state?.segments.count == n - 1, "collimate: undo last turn")
        await liveStream(c)
        app.nightVision = true
        check(app.nightVision, "collimate: night vision on")
        app.nightVision = false
        await c.close()
        check(c.state?.running == false, "collimate: stopped")
        await collimateProfiles(app)
    }

    /// The Collimate tab follows the setup's telescope type: an SCT adjusts its secondary seen from the front
    /// in 1/16-turn probes; a refractor is refused with the reason. The scope type is restored afterwards.
    static func collimateProfiles(_ app: AppModel) async {
        let eq = app.equipment, c = app.collimate
        await eq.load()
        guard let setup = eq.setups.first(where: { $0.name == eq.active }), let si = eq.scopes.firstIndex(where: { $0.name == setup.scope }) else {
            check(false, "collimate profiles: an active setup"); return
        }
        let kind = eq.scopes[si].kind
        defer { Task { @MainActor in eq.scopes[si].kind = kind; await eq.save(); await c.loadTelescope() } }
        eq.scopes[si].kind = "schmidt-cassegrain"
        await eq.save()
        await c.openSimulator(seed: 7)
        await SelfTest.waitFor(20) { c.state?.guide.phase == "probe-a" }
        check(c.state?.profile?.kind == "schmidt-cassegrain" && c.state?.adjusted?.key == "secondary" && c.state?.adjusted?.view == "front"
              && c.state?.options.probeSixteenths == 1 && c.state?.guide.text.contains("seen from the front") == true,
              "collimate: Schmidt-Cassegrain secondary, seen from the front, 1/16-turn probe (\(c.state?.guide.text ?? "none"))")
        // the setup changes while the simulator runs: the session follows (the view calls setupChanged)
        eq.scopes[si].kind = "newtonian"
        await eq.save()
        await c.setupChanged()
        check(c.isOpen && c.state?.profile?.kind == "newtonian" && c.state?.adjusted?.key == "primary"
              && c.state?.segments.count == 1 && c.notice?.contains("Newtonian") == true,
              "collimate: setup changed while running -> Newtonian session on the same source (\(c.notice ?? "no note"))")
        eq.scopes[si].kind = "refractor"
        await eq.save()
        await c.setupChanged()
        check(!c.isOpen && c.image == nil && c.telescope?.ready == false,
              "collimate: setup changed to a refractor while running -> stopped, stage shows why")
        await c.openSimulator(seed: 7)
        check(c.telescope?.ready == false && c.telescope?.message.contains("not supported") == true && c.state?.running != true,
              "collimate: refractor refused with the reason (\(c.telescope?.message.prefix(60) ?? "none"))")
        eq.scopes[si].kind = kind
        await eq.save()
        await c.loadTelescope()
        check(c.telescope?.ready == true && c.telescope?.kind == kind, "collimate: telescope type restored (\(kind))")
    }
}

extension TabTests {
    /// A fake capture-program window: grey UI, bright buttons and text, and a defocused star with the
    /// shadow 15 % right of centre.
    static func fakeWindow(width: Int = 900, height: Int = 600) -> CGImage? {
        guard let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return nil }
        ctx.setFillColor(CGColor(gray: 0.18, alpha: 1)); ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        ctx.setFillColor(CGColor(gray: 0.02, alpha: 1)); ctx.fill(CGRect(x: 180, y: 0, width: width - 180, height: height - 40))
        ctx.setFillColor(CGColor(gray: 0.95, alpha: 1))
        for k in 0..<8 { ctx.fill(CGRect(x: 14, y: 40 + k * 60, width: 150, height: 14)) }   // labels
        ctx.fill(CGRect(x: 200, y: height - 30, width: 300, height: 18))                       // title text
        let c = CGPoint(x: 560, y: 300), r = 110.0
        ctx.setFillColor(CGColor(gray: 0.85, alpha: 1))
        ctx.fillEllipse(in: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r))
        ctx.setFillColor(CGColor(gray: 0.02, alpha: 1))
        let hr = 0.35 * r, hx = c.x + 0.15 * r
        ctx.fillEllipse(in: CGRect(x: hx - hr, y: c.y - hr, width: 2 * hr, height: 2 * hr))
        return ctx.makeImage()
    }

    /// The live-window path without a real window: same grey conversion, push, region crop.
    static func liveStream(_ c: CollimateStore) async {
        guard let img = fakeWindow() else { check(false, "collimate live: fake window"); return }
        await c.openStream()
        check(c.state?.source == "stream" && c.state?.running == true, "collimate live: stream session open")
        for _ in 0..<4 { if let f = greyFrame(img, region: nil) { await c.push(f, name: "FakeCap") } }
        await SelfTest.waitFor(10) { (c.state?.current?.n ?? 0) >= 4 && c.image != nil }
        let off = c.state?.current?.offX ?? 0
        check(abs(off - 0.15) < 0.01 && c.state?.last?.ok == true,
              "collimate live: whole-window frames measured past the UI clutter (\(String(format: "%.3f", off)))")
        c.region = CGRect(x: 0.4, y: 0.2, width: 0.45, height: 0.6)
        if let f = greyFrame(img, region: c.region) {
            check(f.width == 405 && f.height == 360, "collimate live: region crop \(f.width) × \(f.height)")
            for _ in 0..<3 { await c.push(f, name: "FakeCap") }
        }
        await SelfTest.waitFor(10) { (c.state?.last?.width ?? 0) == 405 }
        check(abs((c.state?.last?.offX ?? 0) - 0.15) < 0.01, "collimate live: region frames keep the offset")
        let big = greyFrame(img, region: nil).map { ($0.width, $0.height) }
        check(big.map { $0.0 <= 900 && $0.1 <= 900 } ?? false, "collimate live: frames binned to ≤ 900 px")
        c.region = nil
        await c.close()
    }
}

extension TabTests {
    /// Selects the simulated planet camera first, so settings saved, reset and restored by a test are its own
    /// (settings are per camera model; another camera, e.g. the fake ToupTek one, may be first in the list).
    static func useSimulator(_ c: CaptureStore) async {
        await c.refresh()
        if c.isRunning, c.selectedID != "sim:planet" { await c.release(all: true) }
        c.selectedID = "sim:planet"
    }

    /// Capture tab on the simulated camera: preview, rate, histogram, controls, ROI, bit depth, release.
    static func capture(_ app: AppModel, _ folder: String) async {
        let c = app.capture
        await useSimulator(c)
        let saved = (c.settings, c.follow)
        defer { (c.settings, c.follow) = saved }
        c.follow = false
        check(c.cameras.contains { $0.id == "sim:planet" }, "capture: cameras listed (\(c.cameras.map(\.name)); \(c.sdkNote ?? ""))")
        c.settings = CameraSettings()
        await c.acquire("capture", camera: "sim:planet")
        await SelfTest.waitFor(20) { c.image != nil && c.stats.fps > 20 && c.stats.target != nil }
        check(c.isRunning && c.image != nil && c.pixelSize == CGSize(width: 480, height: 480),
              "capture: live preview 480 × 480 (\(Int(c.pixelSize.width)) × \(Int(c.pixelSize.height)))")
        check(c.stats.fps > 20, "capture: frame rate (\(String(format: "%.0f", c.stats.fps)) fps)")
        check(c.stats.histogram.count == 3 && (30...90).contains(c.stats.peakPct),
              "capture: RGGB histogram, peak \(String(format: "%.0f", c.stats.peakPct)) %")
        if let t = c.stats.target {
            check(abs(t.x - 240) < 20 && abs(t.y - 240) < 20 && (120...170).contains(t.radius),
                  "capture: planet found at \(Int(t.x)), \(Int(t.y)) r \(Int(t.radius))")
        }
        let peak = c.stats.peakPct
        c.settings.exposureUs = 10_000
        await SelfTest.waitFor(10) { c.stats.peakPct < peak * 0.7 }
        check(c.stats.peakPct < peak * 0.7, "capture: shorter exposure darkens (\(Int(peak)) -> \(Int(c.stats.peakPct)) %)")
        c.settings.width = 320; c.settings.height = 320
        await SelfTest.waitFor(10) { c.pixelSize.width == 320 }
        check(c.pixelSize == CGSize(width: 320, height: 320), "capture: ROI 320 × 320 restarts video")
        c.settings.raw16 = true
        await SelfTest.waitFor(10) { c.stats.raw16 }
        check(c.stats.raw16 && c.stats.histogram.count == 3, "capture: RAW16")
        c.settings.raw16 = false; c.settings.width = 480; c.settings.height = 480
        c.settings.centerX = 0.45
        await SelfTest.waitFor(10) { (c.stats.target?.x ?? 0) > 300 }
        let off = c.stats.target?.x ?? 0
        c.centreOnTarget()
        await SelfTest.waitFor(10) { abs((c.stats.target?.x ?? 0) - 240) < 20 }
        check(off > 300 && abs((c.stats.target?.x ?? 0) - 240) < 20,
              "capture: centre on the planet (\(Int(off)) -> \(Int(c.stats.target?.x ?? 0)))")
        await c.release("capture")
        check(!c.isRunning, "capture: camera released")
    }

    /// Recording (8b) on the simulated camera: SER layout, header, per-frame UTC timestamps, sidecar,
    /// ASICap-style name, then the service ingests it with the SER times.
    static func captureRecord(_ app: AppModel, _ folder: String) async {
        let c = app.capture
        await useSimulator(c)
        let saved = (c.settings, c.root, c.target, c.limitKind, c.limitFrames, c.follow, c.presets, c.autoIngest)
        defer {
            (c.settings, c.root, c.target, c.limitKind, c.limitFrames, c.follow, c.presets, c.autoIngest) = saved
            CapturePreset.save(saved.6, for: c.settingsKey)
        }
        let root = NSTemporaryDirectory() + "derot-capture-\(UUID().uuidString.prefix(8))"
        c.root = root; c.target = "Saturn"; c.limitKind = "frames"; c.limitFrames = 300; c.follow = true; c.autoIngest = true
        var st = CameraSettings(); st.exposureUs = 5000; st.gain = 360
        c.settings = st
        await c.acquire("capture", camera: "sim:planet")
        await SelfTest.waitFor(10) { c.stats.frames > 5 }
        let t0 = Date()
        await c.record()
        check(c.controller?.isRecording == true, "record: started (\(c.error ?? ""))")
        await SelfTest.waitFor(30) { c.stats.recording?.finished == true && !c.recordings.isEmpty }
        let secs = Date().timeIntervalSince(t0)
        guard let r = c.recordings.first else { check(false, "record: finished"); await c.release(all: true); return }
        let url = URL(fileURLWithPath: r.path)
        let dayDir = url.deletingLastPathComponent().lastPathComponent
        check(url.lastPathComponent.range(of: #"^\d{4}-\d{2}-\d{2}-\d{4}_\d-Saturn\.ser$"#, options: .regularExpression) != nil
              && dayDir.hasSuffix("Z") && url.path.contains("/Saturn/"),
              "record: named like ASICap (\(url.path.replacingOccurrences(of: root, with: "<root>")))")
        check(r.frames == 300 && r.dropped == 0 && r.error == nil,
              "record: 300 frames, 0 dropped in \(String(format: "%.1f", secs)) s (\(r.frames), \(r.dropped), \(r.error ?? "ok"))")
        let data = (try? Data(contentsOf: url)) ?? Data()
        let frameBytes = 480 * 480
        check(data.count == 178 + 300 * frameBytes + 300 * 8, "record: SER size = header + frames + timestamps (\(data.count))")
        func i32(_ o: Int) -> Int { Int(data.subdata(in: o..<o + 4).withUnsafeBytes { $0.loadUnaligned(as: Int32.self) }) }
        func i64(_ o: Int) -> Int64 { data.subdata(in: o..<o + 8).withUnsafeBytes { $0.loadUnaligned(as: Int64.self) } }
        if data.count > 178 + 300 * frameBytes {
            check(String(decoding: data.prefix(14), as: UTF8.self) == "LUCAM-RECORDER" && i32(18) == 8 && i32(26) == 480
                  && i32(30) == 480 && i32(34) == 8 && i32(38) == 300, "record: SER header (RGGB, 480 × 480, 8 bit, 300 frames)")
            let base = 178 + 300 * frameBytes
            let ticks = (0..<300).map { i64(base + $0 * 8) }
            let steps = zip(ticks.dropFirst(), ticks).map { Double($0 - $1) / 1e7 }
            let now = serTicks(Date())
            check(steps.allSatisfy { $0 > 0 } && abs(Double(now - ticks.last!) / 1e7) < 5 && i64(170) == ticks.first!,
                  "record: UTC timestamps rise, end \(String(format: "%.2f", Double(now - ticks.last!) / 1e7)) s ago, header = first")
            let mean = steps.reduce(0, +) / Double(steps.count)
            check(abs(1 / mean - r.fpsEstimate) < 20, "record: timestamp rate \(String(format: "%.0f", 1 / mean)) fps")
        }
        let side = url.appendingPathExtension("capture.json")
        let js = (try? JSONSerialization.jsonObject(with: Data(contentsOf: side))) as? [String: Any]
        check((js?["frames"] as? Int) == 300 && (js?["gain"] as? Int) == 360 && js?["start_utc"] != nil && js?["roi"] != nil,
              "record: sidecar \(side.lastPathComponent)")
        check(c.presets["Saturn"]?.gain == 360 && c.presets["Saturn"]?.limitFrames == 300, "record: Saturn preset remembers these settings")
        await SelfTest.waitFor(60) { (c.ingestNotes[r.path] ?? "ingesting…") != "ingesting…" }
        let note = c.ingestNotes[r.path] ?? "ingesting…"
        check(!note.hasPrefix("ingest"), "record: auto-ingest ran (\(c.ingestNotes[r.path] ?? "none"))")
        await c.release(all: true)
        // the service reads it like any capture, with the SER times
        await app.stack.open(url.deletingLastPathComponent().path)
        check(app.stack.captures.count == 1, "record: Stack lists the capture")
        await app.stack.run([url.path], analyseOnly: true)
        let cap = app.stack.captures.first
        check(cap?.frames == 300 && (cap?.times ?? "").localizedCaseInsensitiveContains("SER"),
              "record: ingest reads it (\(cap?.frames ?? 0) frames, times: \(cap?.times ?? "-"))")
        try? FileManager.default.removeItem(atPath: root)
    }

    /// 8c on the simulated camera: per-target presets, expected disc, seeing trace, highest planet.
    static func capturePlan(_ app: AppModel, _ folder: String) async {
        let c = app.capture
        await useSimulator(c)
        let saved = (c.settings, c.target, c.presets, c.limitKind, c.limitFrames, c.limitSeconds, c.follow)
        defer {
            (c.settings, c.target, c.presets, c.limitKind, c.limitFrames, c.limitSeconds, c.follow) = saved
            CapturePreset.save(saved.2, for: c.settingsKey)
        }
        c.presets = [:]
        c.settings = CameraSettings()   // the app's saved settings are the owner's (the self-test shares them)
        c.target = "Saturn"; c.target = "Jupiter"
        check(c.settings.exposureUs == 8000 && c.limitKind == "seconds", "capture plan: Jupiter defaults applied")
        c.settings.gain = 333; c.rememberPreset()
        c.target = "Saturn"
        check(c.settings.exposureUs == 20_000 && c.settings.gain == 300, "capture plan: Saturn defaults applied")
        c.target = "Jupiter"
        check(c.settings.gain == 333, "capture plan: Jupiter preset remembered")
        c.resetPreset()
        check(c.settings.gain == 275 && c.presets["Jupiter"] == nil, "capture plan: reset to defaults")
        c.target = "Saturn"
        await c.loadPlanets(force: true)
        let d = c.expectedDiscPx ?? 0
        check((60...200).contains(d), "capture plan: expected Saturn disc \(String(format: "%.0f", d)) px (setup \(c.planets?.setup ?? "-"))")
        c.follow = false
        await c.acquire("capture", camera: "sim:planet")
        await SelfTest.waitFor(25) { c.seeing.count >= 60 && c.seeingNow != nil }
        let vs = c.seeing.map(\.v)
        let mean = vs.reduce(0, +) / Double(max(vs.count, 1))
        let sd = (vs.map { ($0 - mean) * ($0 - mean) }.reduce(0, +) / Double(max(vs.count, 1))).squareRoot()
        check(vs.count >= 60 && mean > 0 && sd / mean > 0.03 && c.seeingNow != nil,
              "capture plan: seeing trace \(vs.count) points, varies \(String(format: "%.0f", sd / max(mean, 1e-9) * 100)) % (\(c.info?.id ?? "-") \(c.stats.width)x\(c.stats.height) \(String(format: "%.0f", c.stats.fps)) fps, frames \(c.stats.frames), peak \(String(format: "%.0f", c.stats.peakPct)) %, target \(c.stats.target.map { String(format: "r %.0f", $0.radius) } ?? "none"), exp \(c.settings.exposureUs) gain \(c.settings.gain) raw16 \(c.settings.raw16) \(c.error ?? ""))")
        await c.release(all: true)
        await c.pickHighest()
        check(c.planets?.site == true ? (c.error == nil || c.error!.contains("10°")) : (c.error ?? "").contains("site"),
              "capture plan: highest planet (\(c.planets?.site == true ? c.target : "no site: \(c.error ?? "")"))")
        c.error = nil
    }

    /// Collimate fed by the camera (simulated defocused star, shadow 6 % right, 3 % up).
    /// ADC helper on the simulated camera: a random hidden ADC and atmosphere; following only the
    /// advice (as a person at the telescope would) brings red and blue within 1 px.
    static func captureADC(_ app: AppModel, _ folder: String) async {
        let a = app.adc, cap = app.capture
        await useSimulator(cap)
        let saved = (cap.settings, cap.follow)
        defer { (cap.settings, cap.follow) = saved }
        cap.follow = false
        cap.settings = CameraSettings()
        a.interval = 0.1
        await a.open(seed: 20261204)
        guard a.isOpen, let sim = a.sim else {
            check(false, "adc: session open on the simulated camera (\(a.error ?? "no session"))"); return
        }
        await SelfTest.waitFor(20) { a.state?.current != nil }
        let atm = sim.adcResidual.map { hypot($0.0, $0.1) } ?? 0
        let first = a.state?.current?.px ?? 0
        check(abs(first - atm) < 0.4, "adc: atmosphere measured \(String(format: "%.2f", first)) px (truth \(String(format: "%.2f", atm)))")
        await a.baseline()
        var steps = 0, phase = ""
        let end = Date().addingTimeInterval(120)
        while Date() < end {
            try? await Task.sleep(for: .milliseconds(1300))   // the median of the last readings settles
            guard let adv = a.state?.advice else { continue }
            phase = adv.phase
            if phase == "done" { break }
            steps += 1
            switch phase {
            case "open": sim.moveADCLever(0.1)
            case "separate":
                let d = max(0.01, abs(adv.alongPx ?? 0) / 9 * 0.7)
                sim.moveADCLever(adv.separate == "open" ? d : -d)
            case "rotate":
                let dir = adv.rotate ?? "cw"
                let deg = adv.rotate == nil ? 6 : min(abs(adv.axisErrorDeg ?? 6), 40) * 0.8
                sim.turnADC(degrees: dir == "cw" ? deg : -deg)
                await a.turned(dir)
            default: break
            }
        }
        let left = sim.adcResidual.map { hypot($0.0, $0.1) } ?? 99
        check(phase == "done" && left < 1.0,
              "adc: set up in \(steps) steps, hidden residual \(String(format: "%.2f", left)) px of \(String(format: "%.1f", atm)) (\(phase); rotation learned \(a.state?.cwLearned == true))")
        a.lever = "4.5"
        await a.save()
        check(a.state?.saved?.lever == 4.5 && a.state?.saved?.practice == true, "adc: lever setting shown, practice not logged")
        await a.close()
        check(!a.isOpen && !cap.isRunning, "adc: helper closed, camera released")
    }

    /// Focus helper: the pure parts, then a focus run on the simulated planet camera with a hidden best focus.
    static func captureFocus(_ app: AppModel, _ folder: String) async {
        // parabola fit: exact curve peaking at 2.3
        let pts = (0...6).map { (x: Double($0), y: 10 - 0.8 * pow(Double($0) - 2.3, 2)) }
        let fit = fitFocus(pts, higherIsBetter: true)
        check(fit?.fitted == true && abs((fit?.best ?? 0) - 2.3) < 0.01, "focus: parabola fit finds the peak (\(fit.map { String(format: "%.2f", $0.best) } ?? "none"))")
        check(fitFocus(Array(pts.prefix(3)), higherIsBetter: true)?.fitted == false, "focus: no turning point yet when the curve still rises")
        // half-flux diameter of a Gaussian star = its FWHM (2.355 sigma)
        let w = 64, sigma = 2.5
        var img = [Float](repeating: 10, count: w * w)
        for y in 0..<w { for x in 0..<w { img[y * w + x] += Float(200 * exp(-(pow(Double(x) - 31.3, 2) + pow(Double(y) - 32.6, 2)) / (2 * sigma * sigma))) } }
        let hfd = halfFluxDiameter(img, width: w, height: w, cx: 30, cy: 33, radius: 16, background: 10) ?? 0
        check(abs(hfd - 2.355 * sigma) < 0.6, "focus: star half-flux diameter \(String(format: "%.2f", hfd)) px (Gaussian FWHM \(String(format: "%.2f", 2.355 * sigma)))")

        let cap = app.capture, f = cap.focus
        await useSimulator(cap)
        let saved = (cap.settings, cap.follow)
        defer { (cap.settings, cap.follow) = saved; f.on = false; f.reset(keepSteps: false); (cap.controller?.device as? SimCamera)?.simulateFocuser(best: nil) }
        cap.follow = false
        cap.settings = CameraSettings()
        await cap.acquire("capture", camera: "sim:planet")
        guard cap.isRunning, let sim = cap.controller?.device as? SimCamera else { check(false, "focus: simulated camera running"); return }
        sim.simulateFocuser(best: 3.4)
        f.on = true
        f.reset(keepSteps: false)
        f.stepPosition = 0; f.stepSize = 1
        var values: [Double] = []
        for _ in 0...6 {
            f.reset()                                      // the window holds the new position only
            try? await Task.sleep(for: .milliseconds(2800))
            values.append(f.current ?? 0)
            f.recordStep()
            sim.moveFocus(1)
        }
        let peak = values.indices.max { values[$0] < values[$1] } ?? -1
        check(f.mode == "planet" && peak >= 2 && peak <= 4 && values[peak] > 1.3 * min(values[0], values[6]),
              "focus: meter peaks near the hidden focus (\(values.map { String(format: "%.1f", $0) }.joined(separator: " ")))")
        let best = f.fit?.best ?? -9
        check(f.fit?.fitted == true && abs(best - 3.4) < 1, "focus: run finds best focus at step \(String(format: "%.2f", best)) (hidden 3.4); \(f.advice)")
        check(f.advice.contains("go back"), "focus: advice says which way to turn")
        await cap.release(all: true)
    }

    static func collimateCamera(_ app: AppModel, _ folder: String) async {
        let c = app.collimate
        await app.capture.refresh()
        await c.startCamera(id: "sim:donut")
        await SelfTest.waitFor(30) { (c.state?.current?.n ?? 0) >= 3 }
        let r = c.state?.current
        check(c.usingCamera && app.capture.uses("collimate") && r != nil,
              "collimate camera: frames measured (\(c.state?.seq ?? 0); \(c.state?.last?.error ?? ""))")
        if let r {
            check(abs(r.offX - 0.06) < 0.02 && abs(r.offY + 0.03) < 0.02,
                  "collimate camera: offset \(String(format: "%.3f, %.3f", r.offX, r.offY)) (truth 0.060, -0.030)")
        }
        await c.close()
        check(!app.capture.isRunning && !c.usingCamera, "collimate camera: camera released on stop")
    }
}

/// Puts a tab into a representative state for screenshots.
@MainActor enum TabDemo {
    static func prepare(_ tab: AppTab, app: AppModel, env: [String: String]) async {
        switch tab {
        case .capture:   // DEROT_SNAPSHOT_CAMERA = camera id (sim:planet, zwo:0) or "zwo" for the first real one
            let c = app.capture
            await c.refresh()
            let want = env["DEROT_SNAPSHOT_CAMERA"] ?? "sim:planet"
            let id = want == "zwo" ? c.cameras.first { !$0.simulated }?.id : want
            print("capture: cameras \(c.cameras.map(\.id)) \(c.sdkNote ?? "")"); fflush(stdout)
            if let e = env["DEROT_SNAPSHOT_EXPOSURE"].flatMap(Double.init) { c.settings.exposureUs = Int(e * 1000) }
            if let g = env["DEROT_SNAPSHOT_GAIN"].flatMap(Int.init) { c.settings.gain = g }
            if let r = env["DEROT_SNAPSHOT_ROI"].flatMap(Int.init) { c.settings.width = r; c.settings.height = r }
            c.stretch = env["DEROT_SNAPSHOT_STRETCH"] == "1"
            if let id { await c.acquire("capture", camera: id) }
            if let secs = env["DEROT_SNAPSHOT_RECORD"].flatMap(Double.init) {   // record N seconds (dev check)
                c.limitKind = "seconds"; c.limitSeconds = secs; c.follow = false
                c.target = env["DEROT_SNAPSHOT_TARGET"] ?? "Saturn"
                if let r = env["DEROT_SNAPSHOT_ROOT"] { c.root = r }
                defer { UserDefaults.standard.removeObject(forKey: "captureRoot") }   // dev checks never keep their folder
                try? await Task.sleep(for: .seconds(2))
                await c.record()
            }
            for k in 0..<Int(env["DEROT_SNAPSHOT_STATS"] ?? "0")! {
                try? await Task.sleep(for: .seconds(1))
                let s = c.stats
                print(String(format: "capture %2d: %.1f fps, frames %d, dropped %d, timeouts %d, restarts %d, peak %.0f %%, %@ °C %@",
                             k, s.fps, s.frames, s.dropped, s.timeouts, s.restarts, s.peakPct,
                             s.temperature.map { String(format: "%.1f", $0) } ?? "-", c.error ?? "")); fflush(stdout)
            }
            if env["DEROT_SNAPSHOT_ADC"] == "1" {   // ADC helper mid-way on the simulated ADC
                let a = app.adc
                c.follow = false
                await a.open(seed: 7)
                await SelfTest.waitFor(15) { a.state?.current != nil }
                await a.baseline()
                a.sim?.moveADCLever(0.3)
                a.sim?.turnADC(degrees: 10)
                try? await Task.sleep(for: .seconds(2))
            }
            if let r = c.recordings.first {
                print("recorded: \(r.path) frames \(r.frames) dropped \(r.dropped) seconds \(String(format: "%.2f", r.seconds)) \(String(format: "%.1f", r.mbPerSecond)) MB/s \(r.error ?? "ok")"); fflush(stdout)
            }
        case .maps:   // DEROT_SNAPSHOT_GLOBE=<map.tif>: that map on the 3D globe in the Maps view
            let d = app.derotate
            if let tif = env["DEROT_SNAPSHOT_GLOBE"] {
                d.mapTif = tif
                await d.showGlobe()
                if let cm = env["DEROT_SNAPSHOT_GLOBE_CM"].flatMap(Double.init) { d.globe.cm = cm }
                if let z = env["DEROT_SNAPSHOT_GLOBE_ZOOM"].flatMap(Double.init) { d.globe.zoom(by: z) }
            }
        case .stack:   // DEROT_SNAPSHOT_APS=0 hides the AP grid; DEROT_SNAPSHOT_STACK_ZOOM=2 zooms on the centre
            let st = app.stack
            await SelfTest.waitFor(20) { st.image != nil }
            if env["DEROT_SNAPSHOT_APS"] == "0" { st.showAPs = false }
            if let n = env["DEROT_SNAPSHOT_FRAME"].flatMap(Int.init) {   // all frames, at frame n (1 = first)
                await st.setShow(.frames)
                st.video.show(n - 1)
                await SelfTest.waitFor(20) { st.video.shown == st.video.index }
            }
            if let z = env["DEROT_SNAPSHOT_STACK_ZOOM"].flatMap(Double.init), z > 0 {
                let w = st.imageSize.width / z, h = st.imageSize.height / z
                st.camera.show(CGRect(x: (st.imageSize.width - w) / 2, y: (st.imageSize.height - h) / 2, width: w, height: h))
            }
        case .ephemeris:
            let e = app.ephemeris
            await e.loadDefaults()
            if let m = env["DEROT_SNAPSHOT_EPHEM"] { e.mode = m }  // planner | nights | planets | table
            if let l = env["DEROT_SNAPSHOT_DISC_LINES"] { e.discLines = Set(l.split(separator: ",").map(String.init)) }
            if let t = env["DEROT_SNAPSHOT_TIMELINE"] { e.timeline = t }  // altitude | moons
            if e.mode != "table" {
                e.planet = env["DEROT_SNAPSHOT_PLANET"] ?? "jupiter"
                if let s = env["DEROT_SNAPSHOT_SITE"] { e.plannerSite = s }
                if let n = env["DEROT_SNAPSHOT_NIGHT"] { e.night = TabTests.utc(n + "T00:00:00") }
                await e.loadNight(force: true)
                if let o = env["DEROT_SNAPSHOT_ORIENT"] { e.orientation = o }   // axis | sky | camera
                if let t = env["DEROT_SNAPSHOT_MOMENT"] { e.cursor = TabTests.utc(t) }
                // note: the disc zoom is a shared UserDefaults setting (the owner's app reads it too)
                if let z = env["DEROT_SNAPSHOT_DISC_ZOOM"].flatMap(Double.init) { e.discZoom = z }
                e.discZoomTask?.cancel()
                e.momentTask?.cancel()
                await e.loadMoment()
                await e.loadDisc()
                // the live globe as while dragging: the moment moved, the picture not yet redrawn
                if let mins = env["DEROT_SNAPSHOT_LIVE_MIN"].flatMap(Double.init) {
                    e.cursor = e.cursor.addingTimeInterval(mins * 60)
                    e.momentTask?.cancel()
                }
            } else {
            e.planet = "saturn"; e.step = "10m"
            e.start = TabTests.utc("2026-11-08T20:30:00"); e.end = TabTests.utc("2026-11-08T22:30:00")
            await e.compute()
            }
        case .night:
            let n = app.night
            await n.loadPresets()
            n.preset = env["DEROT_SNAPSHOT_PRESET"] ?? "single-mid"
            if let f = app.measure.folder { n.add(URL(fileURLWithPath: f).deletingLastPathComponent().path) }
            await SelfTest.waitFor(20) { !n.groups.isEmpty }
            if env["DEROT_SNAPSHOT_RUN"] == "1" { await n.run() }
        case .derotate:
            let d = app.derotate
            if let f = app.measure.folder, d.folder != f { await d.open(f) }
            if let tif = env["DEROT_SNAPSHOT_GLOBE"] {   // a saved map (<...>_map_<system>.tif) on the 3D globe
                d.mapTif = tif
                await d.showGlobe()
                if let cm = env["DEROT_SNAPSHOT_GLOBE_CM"].flatMap(Double.init) { d.globe.cm = cm }
                if let z = env["DEROT_SNAPSHOT_GLOBE_ZOOM"].flatMap(Double.init) { d.globe.zoom(by: z) }
            }
            if env["DEROT_SNAPSHOT_GLOBE"] != nil { return }
            if env["DEROT_SNAPSHOT_FILTERS"] == "1" {   // Venus: the filter table (+ ghost when tagged)
                await app.uvir.openTable(for: d.folder ?? app.measure.folder)
                if !app.uvir.tagged { await app.uvir.suggest() }
                return
            }
            if let c = env["DEROT_SNAPSHOT_COLOUR"] {   // Venus: a colour (UV + IR) picture on the stage
                await app.uvir.refresh(d.folder)
                d.uvirRoot = app.uvir.tagged ? app.uvir.root : nil
                d.showColour(c)
                return
            }
            await SelfTest.waitFor(120) { d.analysis != nil }
            if env["DEROT_SNAPSHOT_RUN"] == "1" { await d.applyRecommended(save: false); await d.run("preview") }
            if env["DEROT_SNAPSHOT_ROLLING"] == "1" {
                d.batchSize = 5; d.batchStep = 2
                await d.run("rolling")
                d.edges = env["DEROT_SNAPSHOT_EDGES"] == "1"
            }
        case .process:
            let p = app.process
            await p.loadMeta()
            if let f = app.measure.folder {
                let d = f + "/derotated"
                await p.openFolder(FileManager.default.fileExists(atPath: d) ? d : f)
            }
            if env["DEROT_SNAPSHOT_FINISH"] != nil {   // Finish steps on (tab: launch argument -recipeGroup Finish): 1 outline, 2 framed, 3 sliders
                await SelfTest.waitFor(30) { p.result != nil && !p.rendering }
                await p.autoAll()
                p.setEnabled("finish_tone", true)
                p.edit(ProcKey(step: "finish_tone", field: "shadows", index: nil, part: 0), 0.25, dragging: false)
                p.moveCurvePoint(1, x: 0.25, y: 0.2, dragging: false)
                p.moveCurvePoint(3, x: 0.75, y: 0.8, dragging: false)
                if env["DEROT_SNAPSHOT_FINISH"] == "3" { p.setEnabled("finish_tone", false); p.setEnabled("finish_detail", true); p.setEnabled("finish_colour", true); p.setEnabled("frame", true); p.setChoice("frame", "crop", "4:3"); return }
                p.setEnabled("finish_tone", env["DEROT_SNAPSHOT_FINISH"] == "1")
                p.setEnabled("frame", true)
                p.setChoice("frame", "crop", "4:3")
                p.edit(ProcKey(step: "frame", field: "rotate_deg", index: nil, part: 0), env["DEROT_SNAPSHOT_FINISH"] == "2" ? 12 : 0, dragging: false)
                p.showFramed = env["DEROT_SNAPSHOT_FINISH"] == "2"
            }
            if env["DEROT_SNAPSHOT_STEPS"] == "1" {
                await SelfTest.waitFor(30) { p.result != nil && !p.rendering && !p.autoing }
                p.setEnabled("background", true)
                p.setEnabled("rgb_balance", true)
                await p.autoAll(keepManual: true)
            }
        case .simulation:
            let s = app.simulation
            if let m = env["DEROT_SNAPSHOT_SIM_MOMENT"] {   // planet,ISO time[,axis|sky|camera]
                let p = m.split(separator: ",").map(String.init)
                await s.openMoment(SimMoment(planet: p[0], time: p[1], orientation: p.count > 2 ? p[2] : "axis"))
            }
            await SelfTest.waitFor(10) { s.shown != nil }
            if s.shown == nil, let f = app.measure.folder ?? CommandLine.arguments.dropFirst().first(where: { !$0.hasPrefix("-") }) {
                await s.openFolder(f)
                await SelfTest.waitFor(30) { s.shown != nil }
            }
            s.showOutlines = env["DEROT_SNAPSHOT_SIM_OUTLINES"] == "1"
            if let o = env["DEROT_SNAPSHOT_SIM_ON"] { s.outlinesOn = o }
            if let z = env["DEROT_SNAPSHOT_SIM_ZOOM"].flatMap(Double.init), let r = s.fitRect {
                s.camera.zoom(by: CGFloat(z) / max(s.camera.scale, 0.05), at: s.camera.toView(Double(r.midX), Double(r.midY)))
                await SelfTest.waitFor(20) { s.renderScale > 1 && !s.rendering }
            }
            if let m = env["DEROT_SNAPSHOT_SIM_MODE"] { s.mode = m }
            if let b = env["DEROT_SNAPSHOT_SIM_BLEND"].flatMap(Double.init) { s.blend = b }
            if s.mode == "blink" { s.blinkSecs = 2 }
        case .maps:   // DEROT_SNAPSHOT_COMBINE = folders (comma-separated): the Combine nights sheet after a scan
            if let roots = env["DEROT_SNAPSHOT_COMBINE"] {
                let c = app.derotate.combine
                c.roots = roots.split(separator: ",").map(String.init)
                c.planet = env["DEROT_SNAPSHOT_PLANET"] ?? "auto"
                c.measure = false   // a picture only: never writes sidecars into those folders
                app.derotate.showCombine = true
                await c.findNights()
            }
        case .stack:
            if let f = app.measure.folder {
                await app.stack.open(f)
                if let c = app.stack.captures.first(where: { $0.stack != nil }) { await app.stack.select(c.path) }
            }
        case .collimate:
            let c = app.collimate
            let seed = Int(env["DEROT_SNAPSHOT_SEED"] ?? "4") ?? 4
            if env["DEROT_SNAPSHOT_LIVE"] == "simulator" {   // practice window through the live path
                await c.openSimulatorWindow(seed: seed)
                print("live: \(c.liveWindow?.label ?? "no simulator window") \(c.error ?? "")"); fflush(stdout)
                await SelfTest.waitFor(20) { c.state?.guide.phase == "probe-a" }
                if env["DEROT_SNAPSHOT_RUN"] == "1" {
                    for _ in 0..<6 {
                        let n = (c.state?.segments.count ?? 0) + 1
                        if c.state?.guide.probe != nil { await c.recordProbe() }
                        else if let a = c.state?.advice, !a.collimated { await c.applyAdvice() }
                        else { break }
                        await SelfTest.waitFor(20) { (c.state?.segments.count ?? 0) == n && (c.state?.current?.n ?? 0) >= 4 }
                    }
                    let t = c.state?.simulator
                    print(String(format: "live: simulator truth %.1f %%, reading %.1f %%, %@",
                                 hypot(t?.trueOffX ?? 0, t?.trueOffY ?? 0) * 100, (c.state?.current?.magnitude ?? -1) * 100,
                                 c.state?.guide.text ?? "")); fflush(stdout)
                }
                break
            }
            await c.openSimulator(seed: seed)
            await SelfTest.waitFor(20) { c.state?.guide.phase == "probe-a" }
            if env["DEROT_SNAPSHOT_RUN"] == "1" {
                for _ in 0..<3 where c.state?.response == nil {
                    await c.recordProbe()
                    let n = c.state?.segments.count ?? 0
                    await SelfTest.waitFor(20) { (c.state?.segments.count ?? 0) == n && (c.state?.current?.n ?? 0) >= 4 }
                }
            }
            app.nightVision = env["DEROT_SNAPSHOT_NV"] == "1"
            if let appName = env["DEROT_SNAPSHOT_LIVE"] {   // dev check: capture a real window
                await c.chooseWindow()
                if let w = c.windows.first(where: { $0.app.localizedCaseInsensitiveContains(appName) }) {
                    c.showWindowPicker = false
                    await c.startLive(w)
                    print("live: capturing \(w.label)"); fflush(stdout)
                } else {
                    print("live: no window for \(appName) (permission: \(!c.needsPermission))"); fflush(stdout)
                }
            }
        default: break
        }
    }
}

extension TabTests {
    /// The left panels' open controls (owner, 2026-12-13): a single file opens wherever the view can
    /// work on one, through the same calls the control and a drop make.
    static func openInputs(_ app: AppModel, _ folder: String) async {
        let fm = FileManager.default
        let caps = folder + "/captures"
        let cap = ((try? fm.contentsOfDirectory(atPath: caps)) ?? []).first { isCapture(URL(fileURLWithPath: $0)) }.map { caps + "/" + $0 }
        check(OpenAccept.session.accepts(URL(fileURLWithPath: folder)) && cap.map { StackView.accept.accepts(URL(fileURLWithPath: $0)) } != false
              && !OpenAccept(folders: true).accepts(URL(fileURLWithPath: cap ?? folder + "/x.ser"))
              && MeasureStore.accept.accepts(URL(fileURLWithPath: folder + "/a.tif")) && !MeasureStore.accept.accepts(URL(fileURLWithPath: folder + "/a.ser")),
              "open control: folders and the view's file types accepted, others refused")
        let m = app.measure
        await m.open(folder)
        guard let img = m.frames.dropFirst().first?.path ?? m.frames.first?.path else { check(false, "open control: no image in the session"); return }
        let dir = URL(fileURLWithPath: img).deletingLastPathComponent().path
        await m.openInput(img, app: app)
        check(m.folder == dir && m.selection == img, "measure: one image opens its folder, that image selected (\(URL(fileURLWithPath: m.selection ?? "none").lastPathComponent))")
        let p = app.process
        await p.openInput(img)
        check(p.path == img && p.files == [img] && p.folder == nil && p.error == nil, "process: one image opens on its own (\(p.error ?? "ok"))")
        let s = app.simulation
        await s.openInput(img)
        check(s.path == img && s.folder == dir && s.error == nil, "simulation: one image opens with its folder listed (\(s.error ?? "ok"))")
        let d = app.derotate
        if let tif = d.mapTif {
            d.mapTif = nil; d.mapOnStage = nil; d.mapImage = nil
            await d.openMap(tif)
            check(d.mapTif == tif && d.mapOnStage == "cyl" && d.mapImage != nil && d.error == nil, "maps: one map .tif opens on the stage (\(d.mapStatus))")
        } else { check(false, "maps: no map to open") }
        let c = app.collimate
        if c.isOpen { await c.close() }
        await c.openInput(img)
        await waitFor(10) { (c.state?.seq ?? 0) > 0 || !(c.state?.errors.isEmpty ?? true) }
        check(c.state?.source == "folder" && c.state?.folder == dir, "collimate: one frame watches its folder and is measured (\(c.state?.seq ?? 0) reading)")
        await c.close()
    }
}
