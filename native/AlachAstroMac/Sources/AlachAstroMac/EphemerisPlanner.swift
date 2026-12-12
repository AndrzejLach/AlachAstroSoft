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
            await loadDisc()   // the disc at the cursor (E2), then the events around this night (E3)
            await loadEvents()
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
        } else if let t = PlannerTime.date(plan?.maxAltTime) {
            cursor = t
        } else {
            cursor = r.lowerBound.addingTimeInterval(r.upperBound.timeIntervalSince(r.lowerBound) / 2)
        }
    }

    func moveCursor(minutes: Double) {
        var t = cursor.addingTimeInterval(minutes * 60)
        if let r = nightRange { t = min(max(t, r.lowerBound), r.upperBound) }
        cursor = t
        scheduleMoment()
    }

    func scheduleMoment() {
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
        let key = "\(m.planet)|\(m.time)|\(m.orientation)|\(sessionRoot() ?? "")"
        guard key != discKey else { return }
        discKey = key
        discBusy = true
        defer { if discKey == key { discBusy = false } }
        var body: [String: JSONValue] = [
            "planet": .string(m.planet), "time": .string(m.time), "orientation": .string(m.orientation),
            "size": .number(520), "texture": .string("auto"), "rings": .string("auto"), "moons": .bool(true),
        ]
        if let r = sessionRoot() { body["session"] = .string(r) }
        do {
            let r: SimMomentReply = try await service.postJSON("api/simulate/moment", body, snake: false)
            guard discKey == key else { return }
            disc = r
            discImage = NSImage(contentsOfFile: r.simPng)
            discError = nil
        } catch {
            guard discKey == key else { return }
            discKey = ""   // try again next time
            disc = nil
            discImage = nil
            discError = error.localizedDescription
        }
    }

    func loadMoment() async {
        guard plan?.needsSite == false else { moment = nil; return }
        let q = ["planet": planet, "time": PlannerTime.string(cursor), "site": plannerSite]
        do {
            moment = try await service.getJSON("api/ephem/moment", q)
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

    private static func shade(_ level: Int) -> Double { [0.30, 0.22, 0.15, 0.08, 0.0][level] }

    var body: some View {
        let pts = store.plannerPoints
        let bands = store.skyBands
        let minAlt = store.plan?.minAltDeg ?? 20
        let observable = (store.plan?.observable ?? []).compactMap { iv -> (Date, Date)? in
            guard let a = PlannerTime.date(iv.start), let b = PlannerTime.date(iv.end) else { return nil }
            return (a, b)
        }
        let cmKey = store.plannerCMKey
        let cmSeries = store.plan?.samples?.cm[cmKey] ?? []
        Chart {
            ForEach(bands) { b in
                RectangleMark(xStart: .value("From", b.start), xEnd: .value("To", b.end),
                              yStart: .value("Low", 0), yEnd: .value("High", 90))
                    .foregroundStyle(Theme.ink.opacity(Self.shade(b.level)))
            }
            ForEach(Array(observable.enumerated()), id: \.offset) { _, iv in
                RectangleMark(xStart: .value("From", iv.0), xEnd: .value("To", iv.1),
                              yStart: .value("Low", 0), yEnd: .value("High", 2.5))
                    .foregroundStyle(Theme.ink.opacity(0.55))
            }
            RuleMark(y: .value("Altitude limit", minAlt))
                .foregroundStyle(Theme.run)
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
            ForEach(pts.filter { $0.alt > -2 }) { p in
                LineMark(x: .value("Time", p.t), y: .value("Altitude", max(p.alt, 0)))
                    .foregroundStyle(Theme.ink)
                    .interpolationMethod(.monotone)
            }
            // the night's events (E3): one lane per moon at the top, the GRS as dots
            ForEach(store.nightEvents) { e in
                if let a = e.startDate, let b = e.endDate {
                    let lane = EventTint.lane(e)
                    if e.kind == "grs" {
                        PointMark(x: .value("GRS", a), y: .value("Lane", 88.0))
                            .foregroundStyle(EventTint.color(e)).symbolSize(28)
                    } else {
                        RectangleMark(xStart: .value("From", a), xEnd: .value("To", b),
                                      yStart: .value("Low", 89 - lane * 4), yEnd: .value("High", 86.5 - lane * 4))
                            .foregroundStyle(EventTint.color(e).opacity(e.kind == "shadow" || e.kind == "double-shadow" ? 1 : 0.45))
                            .cornerRadius(1.5)
                    }
                }
            }
            RuleMark(x: .value("Moment", store.cursor))
                .foregroundStyle(Theme.astro)
                .lineStyle(StrokeStyle(lineWidth: 2))
        }
        .chartYScale(domain: 0...90)
        .chartXScale(domain: store.nightRange ?? Date()...Date().addingTimeInterval(3600))
        .chartYAxis {
            AxisMarks(position: .leading, values: [0, 20, 40, 60, 80]) { v in
                AxisGridLine().foregroundStyle(Theme.line)
                AxisValueLabel { Text("\(v.as(Int.self) ?? 0)°").monospacedDigit() }
            }
        }
        .chartXAxis {
            AxisMarks(values: .stride(by: .hour, count: 2)) { v in
                AxisGridLine().foregroundStyle(Theme.line.opacity(0.5))
                AxisValueLabel {
                    if let d = v.as(Date.self) {
                        VStack(spacing: 1) {
                            Text(PlannerTime.utHM.string(from: d)).monospacedDigit()
                            Text(PlannerTime.localHM.string(from: d)).foregroundStyle(.secondary).monospacedDigit()
                            if let i = store.sampleIndex(d), i < cmSeries.count {
                                Text("\(cmKey) \(Int(cmSeries[i].rounded()))°").foregroundStyle(.secondary).monospacedDigit()
                            }
                        }
                        .font(.caption2)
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

/// Sunset … sunrise and the planet's rising, transit and setting, one line each.
struct NightSummary: View {
    @Environment(EphemerisStore.self) private var store

    var body: some View {
        let p = store.plan
        let hours = (p?.observableMinutes ?? 0) / 60
        HStack(alignment: .top, spacing: 22) {
            fact("Sunset", PlannerTime.both(PlannerTime.date(p?.sunset)))
            fact("Dark (Sun < \(fmt(p?.sunLimitDeg))°)",
                 p?.dark.map { "\(PlannerTime.both(PlannerTime.date($0.start))) – \(PlannerTime.both(PlannerTime.date($0.end)))" } ?? "no darkness")
            fact("Rises", PlannerTime.both(PlannerTime.date(p?.planetRise)))
            fact("Highest", "\(fmt(p?.maxAltDeg))° at \(PlannerTime.both(PlannerTime.date(p?.maxAltTime)))")
            fact("Sets", PlannerTime.both(PlannerTime.date(p?.planetSet)))
            fact("Observable (> \(fmt(p?.minAltDeg))°)", hours > 0 ? String(format: "%.1f h", hours) : "not tonight")
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }

    private func fmt(_ v: Double?) -> String { v.map { String(format: "%g", ($0 * 10).rounded() / 10) } ?? "—" }

    private func fact(_ title: String, _ value: String) -> some View {
        // "20:15 UT · 21:15" -> UT on the line, local time under it in secondary ink
        return VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(PlannerTime.utOnly(value)).font(.callout).monospacedDigit()
            if value.contains(" UT · ") {
                Text(PlannerTime.localOnly(value) + " local").font(.caption).foregroundStyle(.secondary).monospacedDigit()
            }
        }
        .lineLimit(1)
        .minimumScaleFactor(0.75)
    }
}

/// The facts at the cursor: sky position, geometry and moons.
struct MomentInspector: View {
    @Environment(EphemerisStore.self) private var store

    private static let keys: [(String, String)] = [
        ("diam eq\"", "Diameter (″)"), ("P", "P (°)"), ("De", "De (°)"), ("Ds", "Ds (°)"),
        ("phase", "Phase (°)"), ("illum", "Illuminated"), ("ring B", "Ring B (°)"), ("dist AU", "Distance (AU)"),
    ]

    var body: some View {
        Form {
            if let m = store.moment {
                Section(PlannerTime.both(PlannerTime.date(m.time))) {
                    if let s = m.sky {
                        row("Altitude", String(format: "%.1f°", s.altDeg))
                        row("Azimuth", String(format: "%.0f°", s.azDeg))
                        row("Airmass", s.airmass.map { String(format: "%.2f", $0) } ?? "below horizon")
                        row("Sun", String(format: "%.1f°", s.sunAltDeg))
                    }
                }
                Section("Central meridian") {
                    ForEach(m.geometry.keys.filter { $0.hasPrefix("CM") }.sorted(), id: \.self) { k in
                        row(k == "CM" ? "CM (IAU)" : k, (m.geometry[k]?.double).map { String(format: "%.1f°", $0) } ?? "—")
                    }
                    if store.planet == "jupiter", let g = store.nextGRS, let d = g.startDate {
                        row("GRS on the CM", PlannerTime.both(d))
                            .hint(store.events?.grs.map { String(format: "GRS at L2 %.0f° on %@, %+.2f°/month: %@", $0.grsLonIi, $0.grsEpoch, $0.grsDriftDegPerMonth, $0.grsSource) } ?? "")
                    }
                }
                Section("Disc") {
                    ForEach(Self.keys.filter { m.geometry[$0.0] != nil }, id: \.0) { k, label in
                        row(label, m.geometry[k]?.display ?? "—")
                    }
                }
                if !m.moons.isEmpty {
                    Section("Moons") {
                        ForEach(Array(m.moons.enumerated()), id: \.offset) { _, r in
                            let state = r["state"]?.string ?? ""
                            let shadow = (r["shadow x"]?.double != nil) ? "shadow on disc" : ""
                            row(r["moon"]?.string ?? "?", [state, shadow].filter { !$0.isEmpty }.joined(separator: ", ").ifEmpty(
                                String(format: "%+.1f R", r["x (R)"]?.double ?? 0)))
                        }
                    }
                }
            } else {
                Text(store.plan?.needsSite == true ? "Set an observing site to plan a night." : "Drag along the timeline.")
                    .foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
    }

    private func row(_ k: String, _ v: String) -> some View {
        LabeledContent(k) { Text(v).monospacedDigit() }
    }
}

extension String {
    func ifEmpty(_ other: String) -> String { isEmpty ? other : self }
}

/// The planner's sidebar: planet, night, limits.
struct PlannerSidebar: View {
    @Environment(EphemerisStore.self) private var store
    @Environment(AppModel.self) private var app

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
                    Button("Tonight") { Task { await store.loadNight(force: true, tonight: true) } }
                        .hint("The night that is now, or the coming one")
                    Button { Task { await store.shiftNight(1) } } label: { Image(systemName: "chevron.right") }
                        .hint("Next night")
                }
                .buttonStyle(.glass).tint(nil)
            }
            if let p = store.plan, !p.needsSite {
                Section("Limits") {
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
                }
            }
            if store.plan?.needsSite == false && store.hasEvents {
                EventsSection()
            }
            if store.plan?.needsSite == true {
                Section {
                    Text("The night planner needs an observing site.").foregroundStyle(.secondary)
                    Button("Set the site…") { app.openSettings("site") }
                        .buttonStyle(.glassProminent).alachTint()
                }
            }
        }
        .formStyle(.grouped)
    }
}

/// The planner's stage: the night's summary over its timeline.
struct PlannerStage: View {
    @Environment(EphemerisStore.self) private var store

    var body: some View {
        VStack(spacing: 0) {
            if store.plan?.needsSite == false {
                NightSummary()
                Divider()
                MomentDisc()
                    .frame(maxWidth: .infinity, minHeight: 200, maxHeight: .infinity)
                Divider()
                NightTimeline()
                    .padding(.horizontal, 16).padding(.vertical, 12)
                    .frame(height: 250)
                HStack(spacing: 14) {
                    legend(Theme.ink.opacity(0.55), "observable")
                    legend(Theme.run, "altitude limit")
                    legend(Theme.astro, "moment (drag)")
                    Text("Shading: day, civil, nautical, astronomical twilight, night").foregroundStyle(.secondary)
                    Spacer()
                    Text("Times UT · local").foregroundStyle(.secondary)
                }
                .font(.caption)
                .padding(.horizontal, 16).padding(.bottom, 10)
            } else {
                ContentUnavailableView("No night plan yet", systemImage: "moon.stars",
                                       description: Text(store.plannerError ?? store.plan?.note ?? "Pick a planet and a night."))
            }
        }
        .overlay(alignment: .top) {
            if let e = store.plannerError, store.plan?.needsSite == false {
                ErrorBanner(text: e) { store.plannerError = nil }
            }
        }
    }

    private func legend(_ c: Color, _ t: String) -> some View {
        HStack(spacing: 4) { RoundedRectangle(cornerRadius: 2).fill(c).frame(width: 12, height: 8); Text(t) }
    }
}


// MARK: - the disc at the moment (E2)

/// The simulated planet at the cursor: map, phase, rings, moons and their shadows (no image).
struct MomentDisc: View {
    @Environment(EphemerisStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        ZStack {
            Color.black
            if let img = store.discImage, let d = store.disc {
                GeometryReader { geo in
                    let side = min(geo.size.width, geo.size.height)
                    let k = side / CGFloat(max(d.width, 1))
                    let ox = (geo.size.width - side) / 2, oy = (geo.size.height - side) / 2
                    Image(nsImage: img).resizable().interpolation(.high)
                        .frame(width: side, height: side).position(x: geo.size.width / 2, y: geo.size.height / 2)
                    ForEach(d.outlines.moons, id: \.name) { m in
                        let x = ox + CGFloat(m.x + 0.5) * k, y = oy + CGFloat(m.y + 0.5) * k
                        // a moon behind the disc is not drawn, so it gets no name
                        let hidden = m.front == false && hypot(m.x - discCentre(d).0, m.y - discCentre(d).1) < discCentre(d).2
                        if !hidden, x > 8, x < geo.size.width - 8, y > 8, y < geo.size.height - 8 {
                            Text(m.name).font(.caption2).foregroundStyle(Theme.skyInk).shadow(color: .black, radius: 2)
                                .position(x: x, y: y - max(CGFloat(m.r) * k, 3) - 9)
                        }
                    }
                }
            } else if let e = store.discError {
                Text(e).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).padding()
            }
            if store.discBusy && store.discImage == nil { ProgressView().controlSize(.small) }
        }
        .overlay(alignment: .topLeading) {
            Text(caption).font(.caption).foregroundStyle(Theme.skyInk.opacity(0.8)).padding(10)
        }
        .overlay(alignment: .bottomTrailing) {
            Button("Open in Simulation", systemImage: "circle.lefthalf.filled") { openInSimulation() }
                .buttonStyle(.glassProminent).alachTint()
                .disabled(store.plan?.needsSite != false)
                .hint("Show this moment in the Simulation tab (zoom, outlines, map options)")
                .padding(12)
        }
        .overlay(alignment: .bottomLeading) {
            if let w = store.disc?.facts["texture"]?.string {
                Text(URL(fileURLWithPath: w).deletingPathExtension().lastPathComponent)
                    .font(.caption2).foregroundStyle(Theme.skyInk.opacity(0.6)).lineLimit(1).padding(10)
            } else if store.disc != nil {
                Text("No map: plain disc (download a reference map in Simulation)")
                    .font(.caption2).foregroundStyle(Theme.skyInk.opacity(0.6)).padding(10)
            }
        }
    }

    /// Disc centre and equatorial radius in picture px, from the moment's measurement.
    private func discCentre(_ d: SimMomentReply) -> (Double, Double, Double) {
        guard case .object(let m)? = d.measurement, case .number(let cx)? = m["center_x"],
              case .number(let cy)? = m["center_y"], case .number(let r)? = m["eq_radius_px"] else { return (0, 0, 0) }
        return (cx, cy, r)
    }

    private var caption: String {
        switch store.orientation {
        case "sky": return "North up, east left"
        case "camera": return "As the camera sees it (the session's measured images)"
        default: return "Planet's north up"
        }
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
