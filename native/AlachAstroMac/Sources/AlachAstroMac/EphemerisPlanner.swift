import Charts
import SwiftUI

// Night planner of the Ephemeris view (docs/design/ephemeris-visual.md, phase E1): the night's
// timeline (twilight, altitude, observable stretches, a cursor) and the facts at the cursor.

struct NightInterval: Decodable, Sendable, Equatable { let start: String; let end: String; let minutes: Double }
struct NightTwilight: Decodable, Sendable { let dusk: String?; let dawn: String? }
struct NightSamples: Decodable, Sendable {
    let time: [String]; let alt: [Double]; let az: [Double]; let sunAlt: [Double]; let diameter: [Double]
    let cm: [String: [Double]]
}
struct NightBest: Decodable, Sendable { let time: String; let altDeg: Double }
struct NightPlanDTO: Decodable, Sendable {
    let needsSite: Bool
    let planet: String
    let note: String?
    let night: String?
    let sunLimitDeg: Double?
    let minAltDeg: Double?
    let start: String?
    let end: String?
    let sunset: String?
    let sunrise: String?
    let twilight: [String: NightTwilight]?
    let dark: NightInterval?
    let planetRise: String?
    let planetTransit: String?
    let planetSet: String?
    let maxAltDeg: Double?
    let maxAltTime: String?
    let observable: [NightInterval]?
    let observableMinutes: Double?
    let samples: NightSamples?
    let best: NightBest?               // the highest observable point
    let dispersion45Arcsec: Double?    // red-blue spread at 45°; at another altitude / tan(altitude)
    let site: PlanSite?
}
struct MomentSky: Decodable, Sendable {
    let altDeg: Double; let azDeg: Double; let airmass: Double?; let parallacticDeg: Double; let sunAltDeg: Double
    let night: String
}
struct MomentDTO: Decodable, Sendable {
    let planet: String
    let time: String
    let geometry: [String: JSONValue]
    let moons: [[String: JSONValue]]
    let sky: MomentSky?
    let facts: MomentFacts?
    let skyMap: [SkyBody]?
}
struct ObservingDTO: Decodable, Sendable { let settings: [String: Double] }

/// One sample of the timeline, as Swift Charts wants it.
struct NightPoint: Identifiable, Sendable { let id: Int; let t: Date; let alt: Double; let sunAlt: Double }
/// A stretch of the night with one sky brightness: day, civil, nautical, astronomical, night.
struct SkyBand: Identifiable, Sendable { let id: Int; let start: Date; let end: Date; let level: Int }

@MainActor enum PlannerTime {
    static let iso: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()
    static func date(_ s: String?) -> Date? { s.flatMap { iso.date(from: $0) } }
    static func string(_ d: Date) -> String { iso.string(from: d) }
    private static func fmt(_ tz: TimeZone, _ pattern: String) -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = tz
        f.dateFormat = pattern
        return f
    }
    static let utHM = fmt(TimeZone(identifier: "UTC")!, "HH:mm")
    static let localHM = fmt(.current, "HH:mm")
    static let day = fmt(TimeZone(identifier: "UTC")!, "yyyy-MM-dd")
    /// "20:15 UT · 21:15" (UT first, local time beside it; owner 2026-12-12), rounded to the minute.
    /// "17:07 UT · 18:07 – 05:53 UT · 06:53" -> "17:07 – 05:53 UT" / "18:07 – 06:53".
    static func utOnly(_ s: String) -> String {
        let ranges = s.components(separatedBy: " – ").map { $0.components(separatedBy: " UT · ").first ?? $0 }
        return ranges.joined(separator: " – ") + (s.contains(" UT · ") ? " UT" : "")
    }
    static func localOnly(_ s: String) -> String {
        s.components(separatedBy: " – ").map { $0.components(separatedBy: " UT · ").last ?? $0 }.joined(separator: " – ")
    }
    static func both(_ d: Date?) -> String {
        guard let d else { return "—" }
        let r = Date(timeIntervalSince1970: (d.timeIntervalSince1970 / 60).rounded() * 60)
        return "\(utHM.string(from: r)) UT · \(localHM.string(from: r))"
    }
}

extension EphemerisStore {
    var plannerPoints: [NightPoint] {
        guard let s = plan?.samples else { return [] }
        return s.time.indices.compactMap { i in
            PlannerTime.date(s.time[i]).map { NightPoint(id: i, t: $0, alt: s.alt[i], sunAlt: s.sunAlt[i]) }
        }
    }

    /// Day / civil / nautical / astronomical / night stretches from the sampled Sun altitude.
    var skyBands: [SkyBand] {
        let pts = plannerPoints
        func level(_ a: Double) -> Int { a > -0.8333 ? 0 : a > -6 ? 1 : a > -12 ? 2 : a > -18 ? 3 : 4 }
        var out: [SkyBand] = []
        for (i, p) in pts.enumerated() {
            let lv = level(p.sunAlt)
            let end = i + 1 < pts.count ? pts[i + 1].t : p.t
            if let last = out.last, last.level == lv {
                out[out.count - 1] = SkyBand(id: last.id, start: last.start, end: end, level: lv)
            } else {
                out.append(SkyBand(id: out.count, start: p.t, end: end, level: lv))
            }
        }
        return out
    }

    var nightRange: ClosedRange<Date>? {
        guard let a = PlannerTime.date(plan?.start), let b = PlannerTime.date(plan?.end), a < b else { return nil }
        return a...b
    }

    /// The night's evening date as the service wants it.
    var nightString: String { PlannerTime.day.string(from: night) }

    func loadNight(force: Bool = false, tonight: Bool = false) async {
        let key = "\(planet)|\(tonight ? "tonight" : nightString)|\(plannerSite)"
        guard force || key != loadedNightKey else { return }
        haltPlay()
        loadedNightKey = key  // a second call while this one runs is not sent again
        plannerBusy = true
        defer { plannerBusy = false }
        var q = ["planet": planet, "site": plannerSite, "step": "5m"]
        if !tonight { q["date"] = nightString }
        do {
            let p: NightPlanDTO = try await service.getJSON("api/ephem/night", q)
            plan = p
            plannerError = nil
            if let n = p.night, let d = PlannerTime.day.date(from: n) { night = d }
            loadedNightKey = "\(planet)|\(nightString)|\(plannerSite)"
            placeCursor()
            await loadMoment()
            await loadDisc()   // the disc at the cursor (E2), the events around this night (E3), the moon strip (E4)
            await loadEvents()
            await loadStrip()
            await loadSeason()
        } catch {
            plannerError = error.localizedDescription
        }
    }

    /// The cursor goes to now when now is in the night, else to the middle of the best stretch.
    func placeCursor() {
        guard let r = nightRange else { return }
        let now = Date()
        if r.contains(now) { cursor = now; return }
        if let best = plan?.observable?.max(by: { $0.minutes < $1.minutes }),
           let a = PlannerTime.date(best.start), let b = PlannerTime.date(best.end) {
            cursor = a.addingTimeInterval(b.timeIntervalSince(a) / 2)
        } else if let d = bestUnobservable {
            cursor = d.t   // not into daylight (ephemeris-audit F2)
        } else if let t = PlannerTime.date(plan?.maxAltTime) {
            cursor = t
        } else {
            cursor = r.lowerBound.addingTimeInterval(r.upperBound.timeIntervalSince(r.lowerBound) / 2)
        }
    }

    static let discBase = 560
    /// Picture size for a zoom: grows with zoom in (up to 2000 px, then the view scales it).
    static func discPicture(_ zoom: Double) -> Int { min(Int((Double(discBase) * max(zoom, 1)).rounded()), 2000) }

    func stepDiscZoom(_ dir: Int) {
        let z = discZoomSteps
        let i = z.firstIndex { $0 >= discZoom - 1e-9 } ?? z.count - 1
        let cur = abs(z[i] - discZoom) < 1e-9 ? i : (dir > 0 ? i - 1 : i)
        discZoom = z[min(max(cur + dir, 0), z.count - 1)]
    }

    /// Pinch: to the nearest zoom step of the new size.
    func zoomDisc(by m: CGFloat) {
        let want = discZoom * Double(m)
        discZoom = discZoomSteps.min { abs(log($0 / want)) < abs(log($1 / want)) } ?? 1
    }

    /// Tonight's night, the moment at the current time when that lies in it.
    func goToNow() async {
        if !(nightRange?.contains(Date()) ?? false) { await loadNight(force: true, tonight: true) }
        if nightRange?.contains(Date()) ?? false { cursor = Date(); scheduleMoment() }
    }

    func moveCursor(minutes: Double) {
        var t = cursor.addingTimeInterval(minutes * 60)
        if let r = nightRange { t = min(max(t, r.lowerBound), r.upperBound) }
        cursor = t
        scheduleMoment()
    }

    /// Ends Play where it is (nothing is drawn: the caller moves the moment next).
    func haltPlay() {
        playTask?.cancel()
        playTask = nil
        if playing { playing = false }
    }

    func scheduleMoment() {
        haltPlay()
        momentTask?.cancel()
        momentTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(120))
            guard !Task.isCancelled else { return }
            await self?.loadMoment()
            guard !Task.isCancelled else { return }
            await self?.loadDisc()
        }
    }

    /// The planet at the cursor, as Simulation gets it from "Open in Simulation".
    var simMoment: SimMoment { SimMoment(planet: planet, time: PlannerTime.string(cursor), orientation: orientation) }

    /// The disc at the moment (POST /api/simulate/moment; the service caches every picture).
    func loadDisc() async {
        guard plan?.needsSite == false else { disc = nil; discImage = nil; return }
        let m = simMoment
        let zoom = drawnZoom
        let at = cursor
        let key = "\(m.planet)|\(m.time)|\(m.orientation)|\(zoom)|\(sessionRoot() ?? "")"
        guard key != discKey else { return }
        discKey = key
        discBusy = true
        defer { if discKey == key { discBusy = false } }
        var body: [String: JSONValue] = [
            "planet": .string(m.planet), "time": .string(m.time), "orientation": .string(m.orientation),
            // zoom in = a bigger picture (the view shows it larger, cropped only by the view);
            // zoom out = the planet smaller in the same picture (room for the moons' orbits)
            "size": .number(Double(Self.discPicture(zoom))), "zoom": .number(min(zoom, 1)), "texture": .string("auto"), "rings": .string("auto"), "moons": .bool(true),
        ]
        if let r = sessionRoot() { body["session"] = .string(r) }
        do {
            let r: SimMomentReply = try await service.postJSON("api/simulate/moment", body, snake: false)
            guard discKey == key else { return }
            liveGlobe.load(r.globe)
            discAt = at
            liveGlobe.show(offsetDays: cursor.timeIntervalSince(at) / 86400)
            disc = r
            discImage = NSImage(contentsOfFile: r.simPng)
            discPictureZoom = zoom
            discError = nil
        } catch {
            guard discKey == key else { return }
            discKey = ""   // try again next time
            liveGlobe.load(nil)
            disc = nil
            discImage = nil
            discError = error.localizedDescription
        }
    }

    /// Download a public reference map for the disc (the Simulation tab's job), then draw again.
    func fetchDiscMap(_ id: String) async {
        guard discFetching == nil else { return }
        discFetching = "Starting…"
        defer { discFetching = nil }
        let job = JobState(title: "Reference map")
        do {
            try await service.runJob("refmaps-fetch", params: ["id": .string(id)], into: job) { [weak self] ev in
                if let t = ev.text { self?.discFetching = t }
            }
            if job.finished != "done" { discError = job.text; return }
            discKey = ""
            await loadDisc()
        } catch { discError = error.localizedDescription }
    }

    func loadMoment() async {
        guard plan?.needsSite == false else { moment = nil; return }
        let q = ["planet": planet, "time": PlannerTime.string(cursor), "site": plannerSite]
        do {
            moment = try await service.getJSON("api/ephem/moment", q)
            if let z = discZoomSteps.first, discZoom < z { discZoom = z }   // a larger planet: its widest view
        } catch {
            plannerError = error.localizedDescription
        }
    }

    func shiftNight(_ days: Int) async {
        night = Calendar(identifier: .gregorian).date(byAdding: .day, value: days, to: night) ?? night
        await loadNight()
    }

    var sunLimitKey: String {
        ["venus", "mercury"].contains(planet) ? "sun_limit_\(planet)_deg" : "sun_limit_deg"
    }

    /// Saves one observing limit (Settings), then remakes the plan.
    func saveLimit(_ key: String, _ value: Double) async {
        do {
            let _: ObservingDTO = try await service.postJSON("api/observing", ["settings": .object([key: .number(value)])], snake: false)
            await loadNight(force: true)
        } catch {
            plannerError = error.localizedDescription
        }
    }
}

/// Altitude over the night with twilight shading, the altitude limit, observable stretches and a cursor.
struct NightTimeline: View {
    @Environment(EphemerisStore.self) private var store

    /// Sky colour: day at the top of the scale, fading through the twilights to none at night.
    static let sky = Theme.color(.init(dark: 0x9FB4D6, light: 0x6F86A8))
    static func skyOpacity(_ sunAlt: Double) -> Double {
        if sunAlt > -0.8333 { return 0.24 }
        let f = max(0, min(1, (sunAlt + 18) / 17.2))
        return 0.18 * f * f
    }

    /// A stretch of the curve above the horizon, observable or not (shared end points keep it whole).
    struct Run: Identifiable { let id: Int; let observable: Bool; let points: [NightPoint] }

    static func runs(_ pts: [NightPoint], observable: [(Date, Date)]) -> [Run] {
        func obs(_ t: Date) -> Bool { observable.contains { t >= $0.0 && t <= $0.1 } }
        var out: [Run] = [], cur: [NightPoint] = [], curObs = false
        func flush() { if cur.count > 1 { out.append(Run(id: out.count, observable: curObs, points: cur)) }; cur = [] }
        for (i, p) in pts.enumerated() {
            let near = p.alt > 0 || (i > 0 && pts[i - 1].alt > 0) || (i + 1 < pts.count && pts[i + 1].alt > 0)
            guard near else { flush(); continue }
            let q = NightPoint(id: p.id, t: p.t, alt: max(p.alt, 0), sunAlt: p.sunAlt)
            let o = p.alt > 0 && obs(p.t)
            if !cur.isEmpty && o != curObs { cur.append(q); flush() }
            if cur.isEmpty { curObs = o }
            cur.append(q)
        }
        flush()
        return out
    }

    /// Altitude at a moment, between samples.
    static func altitude(_ pts: [NightPoint], at t: Date) -> Double? {
        guard let k = pts.firstIndex(where: { $0.t >= t }), k > 0 else { return pts.first(where: { $0.t == t })?.alt }
        let a = pts[k - 1], b = pts[k]
        let f = t.timeIntervalSince(a.t) / max(1, b.t.timeIntervalSince(a.t))
        return a.alt + (b.alt - a.alt) * f
    }

    /// No second name where it would lie on the event before it in the same lane (one moon's
    /// eclipse running into its occultation).
    static func named(_ e: EventDTO, among all: [EventDTO], lane: (EventDTO) -> Double) -> Bool {
        guard let a = e.startDate else { return false }
        return !all.contains { o in
            guard o.id != e.id, lane(o) == lane(e), let s = o.startDate, let t = o.endDate else { return false }
            return s < a && t > a.addingTimeInterval(-3600)
        }
    }

    /// The name beside an event's mark in the lanes: the moon, GRS, or the moons of a double shadow.
    static func laneLabel(_ e: EventDTO) -> some View {
        let t: String
        switch e.kind {
        case "grs": t = "GRS"
        case "double-shadow": t = e.moons.joined(separator: " + ")
        case "mutual-occultation", "mutual-eclipse": t = e.moons.joined(separator: " → ")
        default: t = e.moons.first ?? ""
        }
        return Text(t).font(.system(size: 9, weight: .medium)).foregroundStyle(EventTint.color(e)).fixedSize()
    }

    /// Two-hourly ticks on whole UT hours, none within an hour of either end (no clipped labels).
    static func ticks(_ r: ClosedRange<Date>) -> [Date] {
        let h = 3600.0
        var t = (r.lowerBound.timeIntervalSince1970 / (2 * h)).rounded(.up) * 2 * h
        var out: [Date] = []
        while t <= r.upperBound.timeIntervalSince1970 {
            let d = Date(timeIntervalSince1970: t)
            if d.timeIntervalSince(r.lowerBound) > 3600, r.upperBound.timeIntervalSince(d) > 3600 { out.append(d) }
            t += 2 * h
        }
        return out
    }

    /// The GRS faces us for a quarter turn (System II, 870.27°/day) either side of its transit.
    static let grsFacing = 90 / 870.27 * 86400

    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { tl in chart(now: tl.date) }   // the "now" line moves
    }

    private func chart(now: Date) -> some View {
        let pts = store.plannerPoints
        let minAlt = store.plan?.minAltDeg ?? 20
        let observable = (store.plan?.observable ?? []).compactMap { iv -> (Date, Date)? in
            guard let a = PlannerTime.date(iv.start), let b = PlannerTime.date(iv.end) else { return nil }
            return (a, b)
        }
        let runs = Self.runs(pts, observable: observable)
        let cmKey = store.plannerCMKey
        let cmSeries = store.plan?.samples?.cm[cmKey] ?? []
        let range = store.nightRange ?? Date()...Date().addingTimeInterval(3600)
        let events = store.nightEvents
        let top: Double = store.hasEvents && store.events != nil && !events.isEmpty ? 116 : 92
        let cursorAlt = Self.altitude(pts, at: store.cursor)
        let highest = PlannerTime.date(store.plan?.maxAltTime)
        let cmAtCursor = store.sampleIndex(store.cursor).flatMap { $0 < cmSeries.count ? cmSeries[$0] : nil }
        return Chart {
            // the sky: day, then the twilights fading into night
            ForEach(pts.indices.dropLast(), id: \.self) { i in
                RectangleMark(xStart: .value("From", pts[i].t), xEnd: .value("To", pts[i + 1].t),
                              yStart: .value("Low", 0), yEnd: .value("High", 90))
                    .foregroundStyle(Self.sky.opacity(Self.skyOpacity((pts[i].sunAlt + pts[i + 1].sunAlt) / 2)))
            }
            RuleMark(y: .value("Altitude limit", minAlt))
                .foregroundStyle(Theme.run.opacity(0.75))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 4]))
                .annotation(position: .top, alignment: .leading, spacing: 2) {
                    Text("limit \(Int(minAlt))°").font(.caption2).foregroundStyle(Theme.run)
                }
            // the planet: filled where it can be imaged, faint where it is up but not observable
            ForEach(runs.filter(\.observable)) { run in
                ForEach(run.points) { p in
                    AreaMark(x: .value("Time", p.t), y: .value("Altitude", p.alt),
                             series: .value("Run", "area\(run.id)"), stacking: .unstacked)
                        .foregroundStyle(LinearGradient(colors: [Theme.ink.opacity(0.22), Theme.ink.opacity(0.02)],
                                                        startPoint: .top, endPoint: .bottom))
                        .interpolationMethod(.monotone)
                }
            }
            ForEach(runs) { run in
                ForEach(run.points) { p in
                    LineMark(x: .value("Time", p.t), y: .value("Altitude", p.alt), series: .value("Run", "line\(run.id)"))
                        .foregroundStyle(Theme.ink.opacity(run.observable ? 1 : 0.4))
                        .lineStyle(StrokeStyle(lineWidth: run.observable ? 2.2 : 1.4, lineCap: .round))
                        .interpolationMethod(.monotone)
                }
            }
            if let t = highest, let a = store.plan?.maxAltDeg, a > 0 {
                // the peak's label gives way to the cursor's when they would overlap
                // (the cursor's readout sits to its right, about 4.5 h wide, just above the point)
                let dt = t.timeIntervalSince(store.cursor) / 3600
                let near = dt > -0.6 && dt < 5 && abs(a - (cursorAlt ?? -99)) < 16
                if near {
                    PointMark(x: .value("Highest", t), y: .value("Altitude", a))
                        .foregroundStyle(Theme.ink).symbolSize(22)
                } else {
                    PointMark(x: .value("Highest", t), y: .value("Altitude", a))
                        .foregroundStyle(Theme.ink).symbolSize(22)
                        .annotation(position: .top, spacing: 4) {
                            Text(String(format: "%.0f°", a)).font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
                        }
                }
            }
            // the night's events (E3), in lanes above the sky: GRS, Io, Europa, Ganymede, Callisto, double shadows
            ForEach(events) { e in
                if let a = e.startDate, let b = e.endDate {
                    let h = 22 / Double(EventTint.lanes(store.planet))
                    let lane = { (x: EventDTO) in EventTint.lane(x, planet: store.planet) }
                    let row = 115 - lane(e) * h
                    if e.kind == "grs" {
                        RectangleMark(xStart: .value("From", max(a.addingTimeInterval(-Self.grsFacing), range.lowerBound)),
                                      xEnd: .value("To", min(a.addingTimeInterval(Self.grsFacing), range.upperBound)),
                                      yStart: .value("Low", row - h * 0.75), yEnd: .value("High", row))
                            .foregroundStyle(EventTint.color(e).opacity(0.3)).cornerRadius(1.5)
                        PointMark(x: .value("GRS", a), y: .value("Lane", row - h * 0.375))
                            .foregroundStyle(EventTint.color(e)).symbolSize(20)
                            .annotation(position: .leading, spacing: 3) { if Self.named(e, among: events, lane: lane) { Self.laneLabel(e) } }
                    } else if e.kind.hasPrefix("mutual"), let p = e.mid {
                        // minutes long: a diamond at the greatest phase, in the dimmed moon's lane
                        PointMark(x: .value("Mutual", p), y: .value("Lane", row - h * 0.375))
                            .symbol(.diamond).foregroundStyle(EventTint.color(e)).symbolSize(26)
                            .annotation(position: .leading, spacing: 3) { if Self.named(e, among: events, lane: lane) { Self.laneLabel(e) } }
                    } else {
                        RectangleMark(xStart: .value("From", a), xEnd: .value("To", b),
                                      yStart: .value("Low", row - h * 0.75), yEnd: .value("High", row))
                            .foregroundStyle(EventTint.color(e).opacity(e.kind == "shadow" || e.kind == "double-shadow" ? 1 : 0.5))
                            .cornerRadius(1.5)
                            .annotation(position: .leading, spacing: 3) { if Self.named(e, among: events, lane: lane) { Self.laneLabel(e) } }
                    }
                }
            }
            // when the window opens and closes
            ForEach(Array(observable.enumerated()), id: \.offset) { _, iv in
                ForEach([iv.0, iv.1], id: \.self) { t in
                    PointMark(x: .value("Window", t), y: .value("Altitude", 0))
                        .foregroundStyle(Theme.ink).symbolSize(10)
                        .annotation(position: t == iv.0 ? .topTrailing : .topLeading, spacing: 2) {
                            Text(PlannerTime.hm(t)).font(.caption2.monospacedDigit()).foregroundStyle(Theme.ink)
                        }
                }
            }
            if range.contains(now) {
                RuleMark(x: .value("Now", now), yStart: .value("Low", 0), yEnd: .value("High", 90))
                    .foregroundStyle(Theme.ink.opacity(0.7)).lineStyle(StrokeStyle(lineWidth: 1, dash: [2, 3]))
                    .annotation(position: .bottom, alignment: .leading, spacing: -14) {
                        Text("now").font(.caption2).foregroundStyle(Theme.ink).padding(.leading, 3)
                    }
            }
            RuleMark(x: .value("Moment", store.cursor), yStart: .value("Low", 0), yEnd: .value("High", 90))
                .foregroundStyle(Theme.astro.opacity(0.9))
                .lineStyle(StrokeStyle(lineWidth: 1.5))
            if let a = cursorAlt, a > 0 {
                PointMark(x: .value("Moment", store.cursor), y: .value("Altitude", a))
                    .symbol { Circle().fill(Theme.astro).stroke(Theme.bg, lineWidth: 2).frame(width: 10, height: 10) }
                    .annotation(position: .topTrailing, spacing: 4,
                                overflowResolution: .init(x: .fit(to: .chart), y: .fit(to: .chart))) {
                        Text("\(PlannerTime.utHM.string(from: store.cursor)) UT · \(Int(a.rounded()))°\(cmAtCursor.map { " · CM \(cmKey) \(Int($0.rounded()))°" } ?? "")")
                            .font(.caption2.monospacedDigit().weight(.medium))
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(Theme.panel.opacity(0.9), in: Capsule())
                            .overlay(Capsule().stroke(Theme.astro.opacity(0.6), lineWidth: 1))
                    }
            }
        }
        .chartYScale(domain: 0...top)
        .chartXScale(domain: range)
        .chartYAxis {
            AxisMarks(position: .leading, values: [0, 30, 60, 90]) { v in
                AxisGridLine().foregroundStyle(Theme.line.opacity(0.6))
                AxisValueLabel { Text("\(v.as(Int.self) ?? 0)°").monospacedDigit() }
            }
        }
        .chartXAxis {
            AxisMarks(values: Self.ticks(range)) { v in
                AxisGridLine().foregroundStyle(Theme.line.opacity(0.35))
                AxisTick(length: 4).foregroundStyle(Theme.line)
                AxisValueLabel {
                    if let d = v.as(Date.self) {
                        VStack(spacing: 1) {
                            Text(PlannerTime.utHM.string(from: d)).monospacedDigit()
                            Text(PlannerTime.localHM.string(from: d)).foregroundStyle(.secondary).monospacedDigit()
                        }
                        .font(.caption2)
                        .fixedSize()   // Charts shortens the last label otherwise ("II 2…")
                    }
                }
            }
        }
        .chartOverlay { proxy in
            GeometryReader { geo in
                Rectangle().fill(.clear).contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0).onChanged { g in
                        guard let frame = proxy.plotFrame else { return }
                        let x = g.location.x - geo[frame].origin.x
                        if let d: Date = proxy.value(atX: x) {
                            if let r = store.nightRange { store.cursor = min(max(d, r.lowerBound), r.upperBound) }
                            store.scheduleMoment()
                        }
                    })
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Altitude over the night")
        .accessibilityValue(store.timelineSummary)
        .accessibilityAdjustableAction { dir in store.moveCursor(minutes: dir == .increment ? 15 : -15) }
    }
}

extension EphemerisStore {
    /// The longitude system shown under the timeline: the planet's derotation default (Jupiter II).
    var plannerCMKey: String {
        let keys = plan?.samples?.cm.keys.sorted() ?? []
        if keys.contains("II") { return "II" }
        if keys.contains("III") { return "III" }
        return keys.first ?? "IAU"
    }

    func sampleIndex(_ d: Date) -> Int? {
        guard let r = nightRange, let n = plan?.samples?.time.count, n > 1 else { return nil }
        let f = d.timeIntervalSince(r.lowerBound) / r.upperBound.timeIntervalSince(r.lowerBound)
        let i = Int((f * Double(n - 1)).rounded())
        return (0..<n).contains(i) ? i : nil
    }

    var timelineSummary: String {
        guard let p = plan, !p.needsSite else { return "No plan" }
        let obs = (p.observable ?? []).map { "\(PlannerTime.both(PlannerTime.date($0.start))) to \(PlannerTime.both(PlannerTime.date($0.end)))" }
        return "Highest \(Int((p.maxAltDeg ?? 0).rounded())) degrees. Observable: \(obs.isEmpty ? "none" : obs.joined(separator: ", ")). Moment \(PlannerTime.both(cursor))."
    }
}

/// The facts at the moment: the sky, what happens next, the central meridian, the moons, the disc.
struct MomentInspector: View {
    @Environment(EphemerisStore.self) private var store
    @AppStorage("ephemeris.discOpen") private var discOpen = false
    @AppStorage("ephemeris.moonsOpen") private var moonsOpen = false

    var body: some View {
        Form {
            if let m = store.moment, let t = PlannerTime.date(m.time) {
                Section {
                    if let s = m.sky {
                        let low = s.altDeg < store.minAlt
                        row("Altitude", String(format: "%.0f°", s.altDeg), warn: low)
                        row("Airmass", s.airmass.map { String(format: "%.2f", $0) } ?? "below horizon", warn: low)
                        row("Azimuth", String(format: "%.0f° ", s.azDeg) + compass(s.azDeg))
                        row("Sun", String(format: "%.0f°", s.sunAltDeg) + " · " + sunState(s.sunAltDeg))
                    }
                } header: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("At \(PlannerTime.hm(t)) UT").font(Theme.brand(17, .semibold)).foregroundStyle(Theme.ink)
                        Text("\(PlannerTime.hm(t, local: true)) local · \(Self.dayName.string(from: t))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    .textCase(nil)
                    .padding(.bottom, 4)
                }
                if let f = m.facts {
                    FactsSection(facts: f, planet: m.planet, parallactic: m.sky?.parallacticDeg)
                }
                if store.hasEvents {
                    let next = store.nextEvents(2)
                    Section("Next") {
                        if next.isEmpty {
                            Text(store.events == nil ? "…" : "No events ahead").foregroundStyle(.secondary)
                        }
                        ForEach(next) { e in
                            LabeledContent { Text(when(e)).monospacedDigit() } label: {
                                Label { Text(shortTitle(e)) } icon: { Image(systemName: e.symbol).foregroundStyle(EventTint.color(e)) }
                            }
                            .contentShape(Rectangle())
                            .onTapGesture { Task { await store.showEvent(e) } }
                            .hint("\(e.title). Click to show it")
                        }
                    }
                }
                Section("Central meridian") {
                    ForEach(m.geometry.keys.filter { $0.hasPrefix("CM") }.sorted(), id: \.self) { k in
                        row(k == "CM" ? "IAU" : String(k.dropFirst(3)), (m.geometry[k]?.double).map { String(format: "%.1f°", $0) } ?? "—")
                    }
                }
                if let st = store.strip, st.planet == store.planet, !st.moons.isEmpty {
                    Section("Moons tonight") {
                        MoonStrip(data: st, height: 260)
                        if !m.moons.isEmpty {
                            DisclosureGroup("At this moment", isExpanded: $moonsOpen) { moonRows(m) }
                        }
                    }
                } else if !m.moons.isEmpty {
                    Section("Moons") { moonRows(m) }
                }
                if let b = m.skyMap, !b.isEmpty {
                    Section("Whole sky") { WholeSkyMap(bodies: b, time: t, planet: m.planet) }
                }
                Section("Disc") {
                    DisclosureGroup(isExpanded: $discOpen) {
                        ForEach(Self.keys.filter { m.geometry[$0.0] != nil }, id: \.0) { k, label, f in
                            row(label, m.geometry[k]?.double.map(f) ?? m.geometry[k]?.display ?? "—")
                        }
                    } label: {
                        Text(discSummary(m)).monospacedDigit().foregroundStyle(.secondary)
                    }
                }
            } else if store.plan?.needsSite != true {
                Text("Drag along the timeline.").foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
    }

    /// Disc values with their units, at a planning precision (audit F8).
    private static let keys: [(String, String, (Double) -> String)] = [
        ("diam eq\"", "Diameter", { String(format: "%.1f″", $0) }),
        ("P", "Pole angle P", { String(format: "%.1f°", $0) }),
        ("De", "De (Earth latitude)", { String(format: "%.2f°", $0) }),
        ("Ds", "Ds (Sun latitude)", { String(format: "%.2f°", $0) }),
        ("phase", "Phase", { String(format: "%.1f°", $0) }),
        ("illum", "Illuminated", { String(format: "%.1f %%", $0 * 100) }),
        ("ring B", "Ring tilt B", { String(format: "%.1f°", $0) }),
        ("dist AU", "Distance", { String(format: "%.3f AU", $0) }),
    ]

    static let dayName: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = .current
        f.dateFormat = "EEE d MMM"
        return f
    }()

    private func discSummary(_ m: MomentDTO) -> String {
        var parts: [String] = []
        if let d = m.geometry["diam eq\""]?.double { parts.append(String(format: "%.1f″", d)) }
        if let b = m.geometry["ring B"]?.double { parts.append(String(format: "B %.1f°", b)) }
        if let p = m.geometry["P"]?.double { parts.append(String(format: "P %.1f°", p)) }
        if let i = m.geometry["illum"]?.double, i < 0.98 { parts.append(String(format: "%.0f %% lit", i * 100)) }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder
    private func moonRows(_ m: MomentDTO) -> some View {
        ForEach(Array(m.moons.enumerated()), id: \.offset) { _, r in
            let state = r["state"]?.string ?? ""
            let shadow = (r["shadow x"]?.double != nil) ? "shadow on disc" : ""
            row(r["moon"]?.string ?? "?", [state, shadow].filter { !$0.isEmpty }.joined(separator: ", ").ifEmpty(
                String(format: "%+.1f radii", r["x (R)"]?.double ?? 0)))
        }
    }

    private func sunState(_ a: Double) -> String {
        a > -0.8333 ? "day" : a > store.sunLimit ? "twilight" : "dark"
    }

    private func shortTitle(_ e: EventDTO) -> String { e.kind == "grs" ? "GRS on the CM" : e.title }

    /// "until 01:26 UT" (under way), "02:39 UT · in 2 h 16 m" (tonight), "Tue 20 · 19:02 UT" (later).
    private func when(_ e: EventDTO) -> String {
        guard let a = e.startDate else { return "" }
        let c = store.cursor
        if a <= c, let b = e.endDate, e.kind != "grs" { return "until \(PlannerTime.hm(b)) UT" }
        let dt = a.timeIntervalSince(c)
        if dt < 18 * 3600 {
            let h = Int(dt / 3600), mi = Int(dt.truncatingRemainder(dividingBy: 3600) / 60)
            return "\(PlannerTime.hm(a)) UT · in " + (h > 0 ? "\(h) h \(mi) m" : "\(mi) m")
        }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "EEE d"
        return "\(f.string(from: a)) · \(PlannerTime.hm(a)) UT"
    }

    private func row(_ k: String, _ v: String, warn: Bool = false) -> some View {
        LabeledContent(k) { Text(v).monospacedDigit().foregroundStyle(warn ? Theme.run : Theme.ink) }
    }
}

extension String {
    func ifEmpty(_ other: String) -> String { isEmpty ? other : self }
}

/// The planner's sidebar: planet and night, then what is coming (events, season), the limits last.
struct PlannerSidebar: View {
    @Environment(EphemerisStore.self) private var store
    @AppStorage("ephemeris.limitsOpen") private var limitsOpen = false

    var body: some View {
        @Bindable var store = store
        Form {
            Section("Target") {
                Picker("Planet", selection: $store.planet) {
                    ForEach(store.planets, id: \.self) { Text($0.capitalized).tag($0) }
                }
                .onChange(of: store.planet) { Task { await store.loadNight() } }
            }
            Section("Night of") {
                DatePicker("Evening", selection: $store.night, displayedComponents: [.date])
                    .environment(\.timeZone, TimeZone(identifier: "UTC")!)
                    .onChange(of: store.night) { Task { await store.loadNight() } }
                HStack {
                    Button { Task { await store.shiftNight(-1) } } label: { Image(systemName: "chevron.left") }
                        .hint("Previous night")
                    Button("Tonight") { Task { await store.goToNow() } }
                        .hint("The night that is now, or the coming one, with the moment at the current time when it is in that night (⌘T)")
                        .keyboardShortcut("t", modifiers: .command)
                    Button { Task { await store.shiftNight(1) } } label: { Image(systemName: "chevron.right") }
                        .hint("Next night")
                }
                .buttonStyle(.glass).tint(nil)
            }
            if store.plan?.needsSite == false && store.hasEvents {
                EventsSection()
            }
            if store.plan?.needsSite == false, let s = store.season, s.nights?.isEmpty == false {
                Section("Season") {
                    SeasonStrip(data: s)
                }
            }
            if let p = store.plan, !p.needsSite {
                Section("Limits") {
                    DisclosureGroup(isExpanded: $limitsOpen) {
                        Stepper(value: Binding(get: { p.sunLimitDeg ?? -12 },
                                               set: { v in Task { await store.saveLimit(store.sunLimitKey, v) } }),
                                in: -18...0, step: 1) {
                            LabeledContent("Sun below", value: String(format: "%g°", p.sunLimitDeg ?? -12))
                        }
                        .hint(["venus", "mercury"].contains(store.planet)
                              ? "\(store.planet.capitalized) is imaged in twilight: its own Sun limit (Settings)"
                              : "Night starts when the Sun is this far below the horizon (−6 civil, −12 nautical, −18 astronomical)")
                        Stepper(value: Binding(get: { p.minAltDeg ?? 20 },
                                               set: { v in Task { await store.saveLimit("min_altitude_deg", v) } }),
                                in: 0...80, step: 5) {
                            LabeledContent("Planet above", value: String(format: "%g°", p.minAltDeg ?? 20))
                        }
                        .hint("Lower than this the seeing is rarely worth it")
                    } label: {
                        Text(String(format: "Sun below %g°, planet above %g°", p.sunLimitDeg ?? -12, p.minAltDeg ?? 20))
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .formStyle(.grouped)
    }
}

/// The planner's stage: the night's summary over its timeline.
struct PlannerStage: View {
    @Environment(EphemerisStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        VStack(spacing: 0) {
            if store.plan?.needsSite == false {
                VerdictHeader()
                Divider()
                MomentDisc()
                    .frame(maxWidth: .infinity, minHeight: 200, maxHeight: .infinity)
                Divider()
                timelineBar
                Group {
                    if store.timeline == "moons", let s = store.strip, s.planet == store.planet { MoonsTimeline(data: s) } else { NightTimeline() }
                }
                .padding(.horizontal, 16).padding(.top, 6).padding(.bottom, 12)
                .frame(height: 244)
                if store.timeline == "moons" && store.hasStrip {
                    HStack(spacing: 14) {
                        legend(Theme.ink.opacity(0.35), store.planet == "saturn" ? "planet, rings around it" : "planet")
                        legend(Theme.astro, "moment (drag)")
                        Text("Dotted: behind the planet or in its shadow").foregroundStyle(.secondary)
                        Spacer()
                        Text("Times: UT, local under it").foregroundStyle(.secondary)
                    }
                    .font(.caption)
                    .padding(.horizontal, 16).padding(.bottom, 10)
                } else { HStack(spacing: 14) {
                    legend(LinearGradient(colors: [Theme.ink.opacity(0.5), Theme.ink.opacity(0.1)], startPoint: .top, endPoint: .bottom), "observable")
                    legend(Theme.run, "altitude limit")
                    legend(Theme.astro, "moment (drag)")
                    legend(LinearGradient(colors: (0...4).map { NightTimeline.sky.opacity(NightTimeline.skyOpacity([5, -3, -9, -15, -20][$0])) },
                                          startPoint: .leading, endPoint: .trailing), "day → twilights → night", width: 30)
                    if store.hasEvents && !store.nightEvents.isEmpty {
                        legend(EventTint.moon("Io"), "events (top): GRS, moons")
                    }
                    Spacer()
                    Text("Times: UT, local under it").foregroundStyle(.secondary)
                }
                .font(.caption)
                .padding(.horizontal, 16).padding(.bottom, 10)
                }
            } else if store.plan?.needsSite == true {
                // one message and one action, in the middle (the sidebar and inspector stay quiet)
                ContentUnavailableView {
                    Label("Where do you observe from?", systemImage: "location.circle")
                } description: {
                    Text("The planner works out twilight, the planet's altitude, the observable hours and the events for your site.")
                } actions: {
                    Button("Set the site…") { app.openSettings("site") }
                        .buttonStyle(.glassProminent).alachTint()
                }
            } else {
                ContentUnavailableView("No night plan yet", systemImage: "moon.stars",
                                       description: Text(store.plannerError ?? store.plan?.note ?? "Pick a planet and a night."))
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)   // the view bar stays at the top when the stage is empty
        .background {  // ⌘← / ⌘→ move the moment (the toolbar buttons that did it are gone)
            Group {
                Button("Earlier") { store.moveCursor(minutes: -15) }.keyboardShortcut(.leftArrow, modifiers: .command)
                Button("Later") { store.moveCursor(minutes: 15) }.keyboardShortcut(.rightArrow, modifiers: .command)
            }
            .opacity(0).allowsHitTesting(false).accessibilityHidden(true)
        }
        .overlay(alignment: .top) {
            if let e = store.plannerError, store.plan?.needsSite == false {
                ErrorBanner(text: e) { store.plannerError = nil }
            }
        }
    }

    /// Altitude | Moons, and Play the night.
    private var timelineBar: some View {
        @Bindable var store = store
        return HStack(spacing: 10) {
            if store.hasStrip {
                Picker("Timeline", selection: $store.timeline) {
                    Text("Altitude").tag("altitude")
                    Text("Moons").tag("moons")
                }
                .pickerStyle(.segmented).labelsHidden().fixedSize()
                .hint("The planet's altitude over the night, or where its moons are")
            }
            Spacer()
            Button { store.togglePlay() } label: {
                Label(store.playing ? "Pause" : "Play the night", systemImage: store.playing ? "pause.fill" : "play.fill")
            }
            .buttonStyle(.glass).tint(nil)
            .hint("Run the moment through the observable hours in 15 seconds. Any drag stops it")
        }
        .controlSize(.small)
        .padding(.horizontal, 16).padding(.top, 8)
    }

    private func legend(_ c: some ShapeStyle, _ t: String, width: CGFloat = 12) -> some View {
        HStack(spacing: 4) {
            RoundedRectangle(cornerRadius: 2).fill(c).frame(width: width, height: 8)
                .overlay(RoundedRectangle(cornerRadius: 2).stroke(Theme.line, lineWidth: 0.5))
            Text(t).foregroundStyle(.secondary)
        }
    }
}


// MARK: - the disc at the moment (E2)

/// Orientation, names and zoom of the disc, on the disc (they used to sit in the toolbar).
struct DiscControls: View {
    @Environment(EphemerisStore.self) private var store

    var body: some View {
        @Bindable var store = store
        VStack(alignment: .trailing, spacing: 8) {
            Picker("Orientation", selection: $store.orientation) {
                Text("Axis up").tag("axis")
                Text("Sky").tag("sky")
                Text("Camera").tag("camera")
            }
            .pickerStyle(.segmented).labelsHidden().fixedSize()
            .hint("Disc orientation. Axis up: the planet's north up, as maps. Sky: north up, east left. Camera: as the open session's measured images")
            HStack(spacing: 6) {
                Menu {
                    ForEach(DiscLine.allCases, id: \.self) { l in
                        Toggle(l.title, isOn: Binding(get: { store.discLines.contains(l.rawValue) }, set: { store.setLine(l, $0) }))
                    }
                    Divider()
                    Button("Save Picture…", systemImage: "square.and.arrow.down") { Task { await store.savePicture() } }
                } label: { Label("Lines", systemImage: "circle.grid.cross") }
                .menuStyle(.button).buttonStyle(.glass).tint(nil).fixedSize()
                .hint("The axis, a grid with degrees, the moons' orbits and the real stars (zoom far out); save the disc as a picture")
                Toggle(isOn: $store.discNames) { Label("Names", systemImage: "textformat") }
                    .toggleStyle(.button).buttonStyle(.glass).tint(Theme.control)
                    .hint("Names of belts and zones, the Great Red Spot, Mars' and Mercury's landmarks, the poles (⇧⌘N)")
                    .keyboardShortcut("n", modifiers: [.command, .shift])
                GlassEffectContainer {
                    HStack(spacing: 0) {
                        ZoomButton(symbol: "minus.magnifyingglass", help: "Zoom out: the moons' orbits, then the stars around (⌘−)",
                                   enabled: store.discZoom > store.discZoomSteps.first!) { store.stepDiscZoom(-1) }
                            .keyboardShortcut("-", modifiers: .command)
                        Button { store.discZoom = 1 } label: {
                            Text(store.discZoom == 1 ? "1×" : String(format: "%g×", store.discZoom))
                                .font(.caption.monospacedDigit()).frame(minWidth: 34, minHeight: 30)
                        }
                        .hint("Default size (⌘0)")
                        .keyboardShortcut("0", modifiers: .command)
                        ZoomButton(symbol: "plus.magnifyingglass", help: "Zoom in on the planet (⌘+)",
                                   enabled: store.discZoom < EphemerisStore.discZooms.last!) { store.stepDiscZoom(1) }
                            .keyboardShortcut("=", modifiers: .command)
                    }
                    .buttonStyle(.plain)
                    .glassEffect(.regular, in: .capsule)
                }
            }
        }
        .controlSize(.small)
    }
}

/// Mouse wheel (or trackpad scroll) over the view: zoom by steps. A local event monitor, so
/// clicks, drags and the controls on top keep working.
struct WheelZoom: NSViewRepresentable {
    let zoom: (CGFloat) -> Void

    func makeNSView(context: Context) -> WheelView { WheelView() }
    func updateNSView(_ v: WheelView, context: Context) { v.zoom = zoom }

    final class WheelView: NSView {
        var zoom: ((CGFloat) -> Void)?
        private var monitor: Any?
        private var acc: CGFloat = 0

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            if let m = monitor { NSEvent.removeMonitor(m); monitor = nil }
            guard window != nil else { return }
            monitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self] e in
                guard let self, let w = self.window, e.window === w,
                      self.bounds.contains(self.convert(e.locationInWindow, from: nil)) else { return e }
                // a wheel click is one step; a trackpad's small deltas add up to one
                self.acc += e.hasPreciseScrollingDeltas ? e.scrollingDeltaY / 40 : e.scrollingDeltaY
                if abs(self.acc) >= 1 {
                    self.zoom?(self.acc > 0 ? 1.3 : 1 / 1.3)
                    self.acc = 0
                }
                return nil
            }
        }

        override func removeFromSuperview() {
            if let m = monitor { NSEvent.removeMonitor(m); monitor = nil }
            super.removeFromSuperview()
        }
    }
}

/// A feature name on the disc: a dot for points, plain text for regions and bands.
struct FeatureLabel: View {
    let feature: DiscFeature

    var body: some View {
        let point = feature.kind == "point"
        HStack(spacing: 3) {
            if point { Circle().fill(Theme.astroOnPlate).frame(width: 4, height: 4) }
            Text(feature.name)
                .font(feature.kind == "band" ? .caption2.weight(.medium) : .caption2)
                .foregroundStyle(feature.kind == "region" ? Theme.skyInk.opacity(0.85) : Theme.astroOnPlate)
        }
        .shadow(color: .black, radius: 2)
        .fixedSize()
        // the dot sits on the feature, the name to its right
        .offset(x: point ? textWidth / 2 - 2 : 0)
    }

    private var textWidth: CGFloat { CGFloat(feature.name.count) * 5.5 + 7 }
}

/// Moons (and, while the live globe stands in, their shadows) from the moment's track, with names.
/// Outside the square picture the moons would be cut off, so they are drawn here; inside it the
/// picture has them, except while the time is dragged.
private struct MoonMarks: View {
    let moons: [MoonTrack.At]
    let live: Bool
    let disc: (Double, Double, Double)   // centre x, y, equatorial radius (picture px)
    let picture: CGSize
    let origin: CGPoint
    let k: CGFloat
    let view: CGSize

    private func point(_ x: Double, _ y: Double) -> CGPoint {
        CGPoint(x: origin.x + CGFloat(x + 0.5) * k, y: origin.y + CGFloat(y + 0.5) * k)
    }
    private func size(_ m: MoonTrack.At) -> CGFloat { max(2 * CGFloat(m.r) * k, 3) }
    private func shadowOnDisc(_ m: MoonTrack.At) -> CGPoint? {
        guard live, let s = m.shadow, hypot(Double(s.x) - disc.0, Double(s.y) - disc.1) < disc.2 * 0.98 else { return nil }
        return point(Double(s.x), Double(s.y))
    }
    private func dotShown(_ m: MoonTrack.At) -> Bool {
        let outside = m.x < 0 || m.y < 0 || m.x >= Double(picture.width) || m.y >= Double(picture.height)
        return !m.hidden && (live || outside)
    }
    /// The name is centred over the moon: shown only when it fits whole in the view.
    private func labelShown(_ p: CGPoint, _ name: String) -> Bool {
        let half = CGFloat(name.count) * 3.2
        return p.x > half + 4 && p.x < view.width - half - 4 && p.y > 8 && p.y < view.height - 8
    }

    var body: some View {
        ForEach(moons, id: \.name) { m in
            if let s = shadowOnDisc(m) {
                Circle().fill(.black).frame(width: size(m), height: size(m)).position(s)
            }
        }
        ForEach(moons, id: \.name) { m in
            if dotShown(m) {
                Circle().fill(Color(white: 0.82)).frame(width: size(m), height: size(m)).position(point(m.x, m.y))
            }
        }
        ForEach(moons, id: \.name) { m in
            let p = point(m.x, m.y)
            // a moon behind the disc or in the planet's shadow is not drawn, so it gets no name
            if !m.hidden && labelShown(p, m.name) {
                Text(m.name).font(.caption2).foregroundStyle(Theme.skyInk).shadow(color: .black, radius: 2)
                    .position(x: p.x, y: p.y - size(m) / 2 - 9)
            }
        }
    }
}

/// The simulated planet at the cursor: map, phase, rings, moons and their shadows (no image).
struct MomentDisc: View {
    @Environment(EphemerisStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        ZStack {
            Color.black
            if let img = store.discImage, let d = store.disc {
                GeometryReader { geo in
                    // the picture's own zoom: a 560 px picture fills the view's short side
                    // drawn at discPictureZoom; scaled to the zoom asked for until the new one comes
                    let pz = store.discPictureZoom
                    let side = min(geo.size.width, geo.size.height) * CGFloat(store.discZoom / min(pz, 1))
                    let k = side / CGFloat(max(d.width, 1))
                    let ox = (geo.size.width - side) / 2, oy = (geo.size.height - side) / 2
                    let live = store.liveShown
                    if live, let g = d.globe {
                        // zooming or moving the moment: the app's globe until the picture comes
                        LiveGlobeView(model: store.liveGlobe, size: geo.size, origin: CGPoint(x: ox, y: oy), k: k)
                            .scaleEffect(x: g.mirrored ? -1 : 1, y: 1)
                    } else {
                        Image(nsImage: img).resizable().interpolation(.high)
                            .frame(width: side, height: side).position(x: geo.size.width / 2, y: geo.size.height / 2)
                    }
                    let radius = CGFloat(discCentre(d).2) * k
                    let mid = CGPoint(x: ox + CGFloat(discCentre(d).0 + 0.5) * k, y: oy + CGFloat(discCentre(d).1 + 0.5) * k)
                    if store.discLines.contains("stars"), let m = store.moment, m.planet == d.planet, let f = m.facts,
                       let eq = m.geometry["diam eq\""]?.double, case .object(let o)? = d.measurement, case .number(let rot)? = o["rotation_deg"] {
                        DiscStars(stars: store.stars, ra: f.raDeg, dec: f.decDeg, rotationDeg: rot, mirrored: o["mirrored"] == .bool(true),
                                  pxPerRadian: radius / CGFloat(eq / 2 / 206264.806), centre: mid,
                                  clear: max(radius * (d.planet == "saturn" ? 2.35 : 1.03), 5))
                    }
                    if store.discZoom >= EphemerisStore.discZoomDrawn || store.discLines.contains("orbits") {
                        DiscLinesView(d: d, lines: store.discZoom >= EphemerisStore.discZoomDrawn ? store.discLines : store.discLines.intersection(["orbits"]),
                                      live: live, names: store.discNames, radius: radius, origin: CGPoint(x: ox, y: oy), k: k)
                    }
                    if radius < 5 {   // far out the disc is under a point: a dot with its name
                        Circle().fill(WholeSkyMap.tint(d.planet)).frame(width: 7, height: 7).position(mid)
                        Text(d.planet.capitalized).font(.caption.weight(.medium)).foregroundStyle(Theme.skyInk)
                            .position(x: mid.x, y: mid.y + 14)
                    }
                    if store.discZoom < EphemerisStore.discZoomDrawn, let m = store.moment, let eq = m.geometry["diam eq\""]?.double, radius > 0 {
                        let deg = Double(geo.size.width / radius) * eq / 2 / 3600
                        Text(deg >= 1 ? String(format: "%.0f° across", deg) : String(format: "%.0f′ across", deg * 60))
                            .font(.caption.monospacedDigit()).foregroundStyle(Theme.skyInk.opacity(0.8))
                            .position(x: geo.size.width / 2, y: geo.size.height - 16)
                    }
                    if store.discNames && !live && store.discZoom >= EphemerisStore.discZoomDrawn {
                        let r = CGFloat(discCentre(d).2) * k
                        ForEach(d.features ?? [], id: \.self) { f in
                            let x = ox + CGFloat(f.x + 0.5) * k, y = oy + CGFloat(f.y + 0.5) * k
                            // bands stack up on a small disc: names only when there is room for them
                            if (f.kind != "band" || r > 110), x > 4, x < geo.size.width - 4, y > 4, y < geo.size.height - 4 {
                                FeatureLabel(feature: f).position(x: x, y: y)
                            }
                        }
                    }
                    // moons from the track: outside the square picture they would be cut off, and
                    // while the globe stands in (time dragged) they and their shadows move with it
                    if radius >= 5 { MoonMarks(moons: d.moonTrack?.at(store.cursor) ?? [], live: live, disc: discCentre(d),
                              picture: CGSize(width: d.width, height: d.height), origin: CGPoint(x: ox, y: oy), k: k,
                              view: geo.size) }
                }
            } else if let e = store.discError {
                Text(e).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).padding()
            }
            if store.discBusy && store.discImage == nil { ProgressView().controlSize(.small) }
        }
        .overlay(alignment: .topLeading) {
            if let w = store.momentWarning, store.disc != nil { MomentBadge(text: w).padding(10) }
        }
        .task(id: store.discLines.contains("stars")) { if store.discLines.contains("stars") { await store.loadStars() } }
        .clipped()
        .background(WheelZoom { store.zoomDisc(by: $0) })
        .overlay(alignment: .topTrailing) { DiscControls().padding(10) }
        .gesture(MagnifyGesture().onEnded { v in store.zoomDisc(by: v.magnification) })
        .overlay(alignment: .bottomTrailing) {
            Button("Open in Simulation", systemImage: "circle.lefthalf.filled") { openInSimulation() }
                .buttonStyle(.glassProminent).alachTint()
                .disabled(store.plan?.needsSite != false)
                .hint("Show this moment in the Simulation tab (zoom, outlines, map options)")
                .padding(12)
        }
        .overlay(alignment: .bottomLeading) {
            if let w = store.disc?.facts["texture"]?.string, let d = store.disc {
                Text(mapName(w, d))
                    .font(.caption2).foregroundStyle(Theme.skyInk.opacity(0.6)).lineLimit(1).padding(10)
                    .hint(w)
            } else if let d = store.disc {
                let offer = (d.refmaps ?? []).first { $0.available && !$0.installed }
                HStack(spacing: 8) {
                    Text(offer == nil ? "No map: plain disc" : "No map yet")
                        .font(.caption2).foregroundStyle(Theme.skyInk.opacity(0.6))
                    if let f = store.discFetching {
                        ProgressView().controlSize(.mini)
                        Text(f).font(.caption2).foregroundStyle(Theme.skyInk.opacity(0.6)).lineLimit(1)
                    } else if let r = offer {
                        Button("Download \(r.title)\(r.size.map { String(format: " (%.1f MB)", Double($0) / 1e6) } ?? "")",
                               systemImage: "arrow.down.circle") { Task { await store.fetchDiscMap(r.id) } }
                            .buttonStyle(.glass).tint(nil).controlSize(.small)
                            .hint("\(r.source). \(r.licence). Downloaded once, checked against its checksum, then used offline, also in Simulation")
                    }
                }
                .padding(10)
            }
        }
    }

    /// Disc centre and equatorial radius in picture px, from the moment's measurement.
    private func discCentre(_ d: SimMomentReply) -> (Double, Double, Double) {
        guard case .object(let m)? = d.measurement, case .number(let cx)? = m["center_x"],
              case .number(let cy)? = m["center_y"], case .number(let r)? = m["eq_radius_px"] else { return (0, 0, 0) }
        return (cx, cy, r)
    }

    /// "Map: Hubble OPAL Jupiter 2025a" for a public map, else the map file's name.
    private func mapName(_ path: String, _ d: SimMomentReply) -> String {
        let file = URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent
        if let r = (d.refmaps ?? []).first(where: { file.hasPrefix($0.id) }) { return "Map: " + r.title }
        return "Map: " + file
    }

    /// Hand the moment to Simulation like the Develop steps hand over results (banner + Undo).
    private func openInSimulation() {
        let sim = app.simulation
        let m = store.simMoment
        let previous = sim.moment == nil ? sim.path : nil
        // the tab's own hand-offs (Measure/Derotate/Process) count as seen, so they do not replace the moment
        sim.processGen = app.process.savedGen
        sim.derotateGen = app.derotate.outcomeGen
        sim.measureGen = app.measure.outcomeGen
        app.session.notes[.simulation] = Handoff(text: "From Ephemeris: \(m.title)", previous: previous)
        app.tab = .simulation
        Task { await sim.openMoment(m) }
    }
}
