import SwiftUI

// "Coming nights" (which night is best for this planet) and "All planets" (what is up on this
// night): docs/design/ephemeris-from-web.md, P3. GET /api/ephem/ahead and /api/ephem/tonight.
// Every row comes from the planner's own night, so opening one shows the same numbers.

struct AheadRow: Decodable, Sendable, Identifiable {
    let planet: String
    let night: String
    let start: String
    let end: String
    let sunset: String?
    let sunrise: String?
    let dark: [String]?
    let observable: [[String]]
    let observableMinutes: Double
    let bestTime: String?
    let bestAltDeg: Double?
    let diameterArcsec: Double
    let illuminated: Double
    let star: Bool
    var id: String { "\(planet)|\(night)" }
}

struct AheadDTO: Decodable, Sendable {
    let needsSite: Bool
    let planet: String?
    let from: String?
    let tonight: String?
    let rows: [AheadRow]
}

extension EphemerisStore {
    static let aheadNights = 45

    /// What the list depends on; the view loads again when it changes.
    var aheadWanted: String {
        let limits = "\(plannerSite)|\(plan?.sunLimitDeg ?? 0)|\(plan?.minAltDeg ?? 0)"
        return mode == "planets" ? "planets|\(nightString)|\(limits)" : "nights|\(planet)|\(aheadFrom)|\(limits)"
    }

    /// The list starts tonight while the shown night is in it, else at the shown night ("" = tonight).
    private var aheadFrom: String {
        let days = night.timeIntervalSince(Date()) / 86400
        return days > -2 && days < Double(Self.aheadNights - 1) ? "" : nightString
    }

    func loadAhead(force: Bool = false) async {
        let key = aheadWanted
        guard mode == "nights" || mode == "planets", force || key != aheadKey else { return }
        aheadKey = key
        aheadBusy = true
        defer { if aheadKey == key { aheadBusy = false } }
        do {
            let r: AheadDTO
            if mode == "planets" {
                r = try await service.getJSON("api/ephem/tonight", ["date": nightString, "site": plannerSite])
            } else {
                r = try await service.getJSON("api/ephem/ahead", ["planet": planet, "from": aheadFrom, "nights": "\(Self.aheadNights)", "site": plannerSite])
            }
            guard aheadKey == key else { return }
            ahead = r
            aheadError = nil
            aheadEvents = [:]
            guard hasEvents, let p = r.planet, let from = r.from else { return }   // a list of nights only
            let ev: EventsDTO = try await service.getJSON("api/ephem/events", ["planet": p, "from": from, "nights": "\(Self.aheadNights)", "site": plannerSite])
            guard aheadKey == key else { return }
            aheadEvents = Dictionary(grouping: ev.events.filter { eventKinds.contains($0.kind) && $0.observable != "none" }, by: \.night)
        } catch {
            guard aheadKey == key else { return }
            aheadKey = ""
            aheadError = error.localizedDescription
        }
    }

    /// A row opens in the planner: its night, or its planet on the shown night.
    func open(_ r: AheadRow) async {
        planet = r.planet
        if let d = PlannerTime.day.date(from: r.night) { night = d }
        mode = "planner"
        await loadNight()
    }

    func open(_ e: EventDTO, planet p: String) async {
        planet = p
        mode = "planner"
        await loadNight()
        await showEvent(e)
    }
}

struct AheadStage: View {
    @Environment(EphemerisStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        let nights = store.mode == "nights"
        VStack(spacing: 0) {
            if let a = store.ahead, !a.needsSite, !a.rows.isEmpty, (a.planet != nil) == nights {
                VStack(alignment: .leading, spacing: 3) {
                    Text(title(a)).font(Theme.brand(26, .semibold))
                    Text(nights ? "Click a night to open it. ★ marks the best ones: high, large and long enough, at least 5 nights apart."
                                : "Click a planet to open it. Each has its own limits (Venus and Mercury are imaged in twilight).")
                        .font(.callout).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 16).padding(.vertical, 10)
                Divider()
                ScrollViewReader { proxy in
                    ScrollView {
                        // the header scrolls in the same width as the rows (a scroll bar that stays takes some)
                        LazyVStack(spacing: 0, pinnedViews: .sectionHeaders) { Section {
                            ForEach(Array(a.rows.enumerated()), id: \.element.id) { i, r in
                                if nights, let m = Self.month(r, after: i > 0 ? a.rows[i - 1] : nil) {
                                    Text(m).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 4)
                                }
                                AheadRowView(row: r, nights: nights, events: nights && store.hasEvents ? store.aheadEvents[r.night] ?? [] : nil,
                                             shown: nights ? r.night == store.nightString : r.planet == store.planet)
                                    .id(r.id)
                            }
                        } header: {
                            AheadHeader(row: a.rows[0], nights: nights, events: nights && store.hasEvents)
                                .background(Color(nsColor: .windowBackgroundColor))
                                .overlay(alignment: .bottom) { Divider() }
                        } }
                        .padding(.bottom, 12)
                    }
                    .onAppear { proxy.scrollTo("\(store.planet)|\(store.nightString)", anchor: .center) }
                }
            } else if store.ahead?.needsSite == true {
                ContentUnavailableView {
                    Label("Where do you observe from?", systemImage: "location.circle")
                } description: {
                    Text("The list works out the observable hours for your site.")
                } actions: {
                    Button("Set the site…") { app.openSettings("site") }.buttonStyle(.glassProminent).alachTint()
                }
            } else if let e = store.aheadError {
                ContentUnavailableView("No list", systemImage: "calendar", description: Text(e))
            } else {
                ProgressView().controlSize(.small).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task(id: store.aheadWanted) { await store.loadAhead() }
    }

    private func title(_ a: AheadDTO) -> String {
        guard let p = a.planet else { return "All planets, night of \(PlannerTime.day.date(from: a.from ?? "").map(SeasonStrip.dayMonth.string) ?? "")" }
        let good = a.rows.filter { $0.observableMinutes > 0 }.count
        let from = a.from == a.tonight ? "" : " from \(a.from ?? "")"
        return "\(p.capitalized): observable on \(good) of \(a.rows.count) nights\(from)"
    }

    static func month(_ r: AheadRow, after p: AheadRow?) -> String? {
        guard p == nil || p!.night.prefix(7) != r.night.prefix(7), let d = PlannerTime.day.date(from: r.night) else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "MMMM yyyy"
        return f.string(from: d)
    }
}

/// Column widths shared by the header and the rows; the strip takes the rest.
private enum AheadCol {
    static let name: CGFloat = 104, hours: CGFloat = 62, window: CGFloat = 96, best: CGFloat = 92, size: CGFloat = 48, events: CGFloat = 58
}

/// Every strip shows the same clock: 3 h to 21 h after the site's noon, so the window can be seen
/// moving from night to night.
struct NightClock {
    static let from = 3.0 * 3600, span = 18.0 * 3600
    let noon: Date

    @MainActor init?(_ r: AheadRow) { guard let d = PlannerTime.date(r.start) else { return nil }; noon = d }
    func x(_ d: Date) -> Double { min(max((d.timeIntervalSince(noon) - Self.from) / Self.span, 0), 1) }

    /// Whole UT hours for the header, every three.
    var ticks: [Date] {
        let a = noon.timeIntervalSince1970 + Self.from
        return stride(from: (a / 10800).rounded(.up) * 10800, to: a + Self.span, by: 10800).map { Date(timeIntervalSince1970: $0) }
    }
}

private struct AheadHeader: View {
    let row: AheadRow
    let nights: Bool
    let events: Bool

    var body: some View {
        HStack(spacing: 12) {
            Text(nights ? "Night" : "Planet").frame(width: AheadCol.name, alignment: .leading)
            GeometryReader { g in
                if let c = NightClock(row) {
                    ForEach(c.ticks, id: \.self) { t in
                        Text(PlannerTime.utHM.string(from: t)).monospacedDigit().fixedSize()
                            .position(x: min(max(CGFloat(c.x(t)) * g.size.width, 14), g.size.width - 14), y: g.size.height / 2)
                    }
                }
            }
            .frame(height: 14)
            Text("Hours").frame(width: AheadCol.hours, alignment: .trailing)
            Text("Window (UT)").frame(width: AheadCol.window, alignment: .trailing)
            Text("Best (UT)").frame(width: AheadCol.best, alignment: .trailing)
            Text("Size").frame(width: AheadCol.size, alignment: .trailing)
            if events { Text("Events").frame(width: AheadCol.events, alignment: .trailing) }
        }
        .font(.caption).foregroundStyle(.secondary)
        .padding(.horizontal, 16).padding(.vertical, 6)
        .accessibilityHidden(true)
    }
}

private struct AheadRowView: View {
    @Environment(EphemerisStore.self) private var store
    let row: AheadRow
    let nights: Bool
    let events: [EventDTO]?   // nil: no events column
    let shown: Bool
    @State private var open = false
    @State private var hover = false

    var body: some View {
        let some = row.observableMinutes > 0
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                Button { Task { await store.open(row) } } label: {
                    HStack(spacing: 12) {
                        name.frame(width: AheadCol.name, alignment: .leading)
                        AheadStrip(row: row, events: events ?? []).frame(height: 16)
                        Text(some ? hours : "—").frame(width: AheadCol.hours, alignment: .trailing)
                        two(window(local: false), window(local: true)).frame(width: AheadCol.window, alignment: .trailing)
                        two(best(local: false), best(local: true)).frame(width: AheadCol.best, alignment: .trailing)
                        Text(String(format: "%.1f″", row.diameterArcsec)).frame(width: AheadCol.size, alignment: .trailing)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(spoken)
                if let ev = events {
                    Group {
                        if ev.isEmpty { Color.clear } else {
                            Button { withAnimation(.smooth(duration: 0.2)) { open.toggle() } } label: {
                                HStack(spacing: 4) {
                                    Text("\(ev.count)")
                                    Image(systemName: "chevron.right").font(.caption2).rotationEffect(.degrees(open ? 90 : 0))
                                }
                                .frame(maxWidth: .infinity, alignment: .trailing).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .hint(open ? "Hide the events" : "Show this night's events")
                            .accessibilityLabel("\(ev.count) events")
                        }
                    }
                    .frame(width: AheadCol.events, height: 24)
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 5)
            if open, let ev = events {
                ForEach(ev.sorted { ($0.startDate ?? .distantPast) < ($1.startDate ?? .distantPast) }) { e in
                    Button { Task { await store.open(e, planet: row.planet) } } label: {
                        HStack(spacing: 8) {
                            Image(systemName: e.symbol).foregroundStyle(EventTint.color(e)).frame(width: 16)
                            Text(times(e)).foregroundStyle(.secondary).frame(width: 110, alignment: .leading)
                            Text(e.title)
                            Spacer(minLength: 0)
                        }
                        .font(.caption).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .padding(.leading, 16 + AheadCol.name + 12).padding(.vertical, 2)
                    .hint("Open this night at the event")
                }
                .padding(.bottom, 4)
            }
        }
        .font(.callout).monospacedDigit()
        .foregroundStyle(some ? Theme.ink : Theme.muted)
        .background(shown ? Theme.astro.opacity(0.13) : hover ? Theme.ink.opacity(0.05) : .clear)
        .overlay(alignment: .leading) { if shown { Rectangle().fill(Theme.astro).frame(width: 3) } }
        .overlay(alignment: .bottom) { Rectangle().fill(Theme.line.opacity(0.5)).frame(height: 0.5) }
        .onHover { hover = $0 }
    }

    @ViewBuilder private var name: some View {
        if nights, let d = PlannerTime.day.date(from: row.night) {
            HStack(spacing: 6) {
                Text(Self.weekday.string(from: d)).foregroundStyle(.secondary).frame(width: 30, alignment: .leading)
                Text(Self.day.string(from: d))
                if row.star { Text("★").hint("One of the best nights here") }
            }
        } else {
            HStack(spacing: 7) {
                Circle().fill(WholeSkyMap.tint(row.planet)).frame(width: 9, height: 9)
                Text(row.planet.capitalized)
            }
        }
    }

    private var hours: String {
        row.observableMinutes < 60 ? "\(Int(row.observableMinutes.rounded())) min" : String(format: "%.1f h", row.observableMinutes / 60)
    }

    private func window(local: Bool) -> String {
        let w = row.observable.compactMap { iv -> (Date, Date)? in
            guard iv.count == 2, let a = PlannerTime.date(iv[0]), let b = PlannerTime.date(iv[1]) else { return nil }
            return (a, b)
        }.max { $0.1.timeIntervalSince($0.0) < $1.1.timeIntervalSince($1.0) }
        return w.map { "\(PlannerTime.hm($0.0, local: local))–\(PlannerTime.hm($0.1, local: local))" } ?? ""
    }

    private func best(local: Bool) -> String {
        guard let t = PlannerTime.date(row.bestTime), let a = row.bestAltDeg else { return "" }
        return PlannerTime.hm(t, local: local) + (local ? "" : " · \(Int(a.rounded()))°")
    }

    /// UT, with the local time under it.
    private func two(_ ut: String, _ local: String) -> some View {
        VStack(alignment: .trailing, spacing: 0) {
            Text(ut)
            Text(local.isEmpty ? " " : local).font(.caption2).foregroundStyle(.secondary)
        }
    }

    private func times(_ e: EventDTO) -> String {
        guard let a = e.startDate, let b = e.endDate else { return "" }
        return e.minutes < 5 || e.kind == "grs" ? "\(PlannerTime.hm(e.mid ?? a)) UT" : "\(PlannerTime.hm(a))–\(PlannerTime.hm(b)) UT"
    }

    private var spoken: String {
        let who = nights ? "Night of \(row.night)" : row.planet.capitalized
        guard row.observableMinutes > 0 else { return "\(who), not observable" }
        return "\(who), \(hours) observable, \(window(local: false)) UT, best \(best(local: false))\(row.star ? ", one of the best nights" : "")"
    }

    private static func fmt(_ p: String) -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = p
        return f
    }
    private static let weekday = fmt("EEE"), day = fmt("d MMM")
}

/// One night as a bar: daylight, twilight, darkness, the observable window, the best moment, events.
private struct AheadStrip: View {
    let row: AheadRow
    let events: [EventDTO]

    var body: some View {
        Canvas { ctx, size in
            guard let c = NightClock(row) else { return }
            func seg(_ a: Date?, _ b: Date?, _ y: CGFloat, _ h: CGFloat, _ col: Color) {
                guard let a, let b else { return }
                let x0 = CGFloat(c.x(a)) * size.width, x1 = CGFloat(c.x(b)) * size.width
                if x1 > x0 { ctx.fill(Path(roundedRect: CGRect(x: x0, y: y, width: x1 - x0, height: h), cornerRadius: 2), with: .color(col)) }
            }
            let h = size.height
            seg(c.noon, c.noon.addingTimeInterval(86400), 0, h, NightTimeline.sky.opacity(0.30))
            // night on top of day: the page behind, then twilight over it
            if let a = PlannerTime.date(row.sunset), let b = PlannerTime.date(row.sunrise) {
                seg(a, b, 0, h, Theme.bg); seg(a, b, 0, h, NightTimeline.sky.opacity(0.14))
            }
            if let d = row.dark, d.count == 2 { seg(PlannerTime.date(d[0]), PlannerTime.date(d[1]), 0, h, Theme.bg) }
            for iv in row.observable where iv.count == 2 {
                seg(PlannerTime.date(iv[0]), PlannerTime.date(iv[1]), h * 0.3, h * 0.4, Theme.ink.opacity(0.55))
            }
            for e in events {
                guard let t = e.mid else { continue }
                let x = CGFloat(c.x(t)) * size.width
                ctx.fill(Path(ellipseIn: CGRect(x: x - 1.5, y: h - 4, width: 3, height: 3)), with: .color(EventTint.color(e)))
            }
            if let t = PlannerTime.date(row.bestTime) {
                let x = CGFloat(c.x(t)) * size.width
                ctx.fill(Path(CGRect(x: x - 1, y: 1, width: 2, height: h - 2)), with: .color(Theme.ink))
            }
        }
        .accessibilityHidden(true)
    }
}
