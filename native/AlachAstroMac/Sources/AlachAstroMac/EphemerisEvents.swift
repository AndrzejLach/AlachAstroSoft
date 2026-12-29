import AppKit
import Charts
import SwiftUI
@preconcurrency import UserNotifications

// MARK: - the event finder (Ephemeris E3, docs/design/ephemeris-visual.md §4; GET /api/ephem/events)

struct EventEndDTO: Decodable, Sendable, Hashable {
    let time: String
    let hidden: Bool
    let planetAltDeg: Double?
    let sunAltDeg: Double?
    let observable: Bool?
}

struct EventDTO: Decodable, Sendable, Identifiable, Hashable {
    let id: String
    let kind: String          // transit | shadow | occultation | eclipse | double-shadow | grs
    let moons: [String]
    let start: EventEndDTO
    let end: EventEndDTO
    let minutes: Double
    let observable: String    // all | part | none | unknown
    let note: String
    let night: String
    let peak: String?   // mutual events: greatest phase

    @MainActor var startDate: Date? { PlannerTime.date(start.time) }
    @MainActor var endDate: Date? { PlannerTime.date(end.time) }
    @MainActor var mid: Date? {
        if let p = PlannerTime.date(peak) { return p }
        guard let a = startDate, let b = endDate else { return nil }
        return a.addingTimeInterval(b.timeIntervalSince(a) / 2)
    }

    var title: String {
        switch kind {
        case "grs": return "GRS on the central meridian"
        case "double-shadow": return (note == "triple" ? "Triple" : "Double") + " shadow transit: " + moons.joined(separator: ", ")
        case "mutual-occultation", "mutual-eclipse":
            let verb = kind == "mutual-occultation" ? "occults" : "eclipses"
            return "\(moons.first ?? "") \(verb) \(moons.last ?? "") (\(note))"
        case "ring-occultation": return "\(moons.first ?? "") \(note.isEmpty ? "behind the rings" : note)"
        case "ring-shadow": return "\(moons.first ?? "") shadow \(note.isEmpty ? "on the rings" : note)"
        default:
            let k = ["transit": "transit", "shadow": "shadow transit", "occultation": "occultation", "eclipse": "eclipse"][kind] ?? kind
            return "\(moons.first ?? "") \(k)"
        }
    }

    var symbol: String {
        switch kind {
        case "transit": return "circle.circle"
        case "shadow": return "circle.fill"
        case "occultation": return "circle.lefthalf.filled"
        case "eclipse": return "moon.fill"
        case "double-shadow": return "circle.grid.2x1.fill"
        case "mutual-occultation": return "circle.and.line.horizontal"
        case "mutual-eclipse": return "circlebadge.2.fill"
        case "ring-occultation": return "circle.dashed"
        case "ring-shadow": return "circle.bottomhalf.filled"
        default: return "smallcircle.filled.circle"
        }
    }
}

struct GrsDTO: Decodable, Sendable, Hashable {
    let grsLonIi: Double
    let grsEpoch: String
    let grsDriftDegPerMonth: Double
    let grsSource: String
    let grsChecked: String?
    let isDefault: Bool
    enum CodingKeys: String, CodingKey {
        case grsLonIi, grsEpoch, grsDriftDegPerMonth, grsSource, grsChecked
        case isDefault = "default"
    }
}

struct EventsDTO: Decodable, Sendable {
    let planet: String
    let from: String
    let to: String
    let nights: Int
    let sunLimitDeg: Double
    let minAltDeg: Double
    let grs: GrsDTO?
    let events: [EventDTO]
    let note: String
}

/// Moon colours (event list, timeline lanes, moon strip): the photo-overlay palette, never the accent.
enum EventTint {
    static let order: [String: [String]] = [
        "jupiter": ["Io", "Europa", "Ganymede", "Callisto"],
        "saturn": ["Mimas", "Enceladus", "Tethys", "Dione", "Rhea", "Titan", "Hyperion", "Iapetus"],
    ]
    static func moon(_ name: String) -> Color {
        switch name {
        case "Io", "Titan": return Theme.runOnPlate
        case "Europa", "Dione": return Theme.skyInk
        case "Ganymede", "Rhea": return Theme.astroOnPlate
        case "Tethys": return Color(hex: 0xB9A6E0)
        case "Enceladus": return Color(hex: 0x9FD8B8)
        case "Mimas": return Color(hex: 0xD9A0A0)
        default: return Theme.muted
        }
    }
    static func color(_ e: EventDTO) -> Color {
        if e.kind == "grs" { return Color(hex: 0xC98B6B) }
        if e.kind == "double-shadow" { return Theme.ink }
        return moon(e.moons.first ?? "")
    }
    /// Lanes above the sky: the GRS (Jupiter), one per moon, double shadows last.
    static func lanes(_ planet: String) -> Int { (order[planet]?.count ?? 4) + 2 }
    static func lane(_ e: EventDTO, planet: String) -> Double {
        let names = order[planet] ?? []
        if e.kind == "grs" { return 0 }
        if e.kind == "double-shadow" { return Double(names.count + 1) }
        // a mutual event sits in the lane of the moon that dims
        let who = e.kind.hasPrefix("mutual") ? e.moons.last : e.moons.first
        return Double((names.firstIndex(of: who ?? "") ?? names.count) + 1)
    }
}

extension EphemerisStore {
    var hasEvents: Bool { ["jupiter", "saturn"].contains(planet) }

    /// The events shown in the list: the kinds chosen, and (by default) only those that can be seen.
    var shownEvents: [EventDTO] {
        (events?.events ?? []).filter { e in
            eventKinds.contains(e.kind) && (!observableOnly || e.observable == "all" || e.observable == "part" || e.observable == "unknown")
        }
    }

    /// Events of the night on the timeline.
    var nightEvents: [EventDTO] { shownEvents.filter { $0.night == nightString } }

    /// The next GRS transit after the cursor (Jupiter), for the facts panel.
    var nextGRS: EventDTO? {
        (events?.events ?? []).filter { $0.kind == "grs" }.first { ($0.startDate ?? .distantPast) >= cursor.addingTimeInterval(-60) }
    }

    /// The events of `eventNights` nights from the shown night; kept while the shown night is inside.
    func loadEvents(force: Bool = false) async {
        guard hasEvents, plan?.needsSite == false else { events = nil; return }
        if !force, let ev = events, ev.planet == planet, ev.from.prefix(10) <= nightString,
           let last = Calendar(identifier: .gregorian).date(byAdding: .day, value: ev.nights - 1,
                                                             to: PlannerTime.day.date(from: String(ev.from.prefix(10))) ?? night),
           nightString <= PlannerTime.day.string(from: last) {
            return
        }
        let key = "\(planet)|\(nightString)|\(plannerSite)|\(eventNights)"
        guard force || key != eventsKey else { return }
        eventsKey = key
        eventsBusy = true
        defer { if eventsKey == key { eventsBusy = false } }
        let q = ["planet": planet, "from": nightString, "nights": "\(eventNights)", "site": plannerSite]
        do {
            let r: EventsDTO = try await service.getJSON("api/ephem/events", q)
            guard eventsKey == key else { return }
            events = r
            eventsError = nil
            scheduleNotifications()
        } catch {
            guard eventsKey == key else { return }
            eventsKey = ""
            eventsError = error.localizedDescription
        }
    }

    /// Go to an event: its night, the cursor at its middle (the GRS: its moment).
    func showEvent(_ e: EventDTO) async {
        selectedEvent = e.id
        if e.night != nightString, let d = PlannerTime.day.date(from: e.night) {
            night = d
            await loadNight()
        }
        if let m = e.mid { cursor = m }
        momentTask?.cancel()
        await loadMoment()
        await loadDisc()
    }

    func setNights(_ n: Int) async {
        eventNights = n
        await loadEvents(force: true)
    }

    // MARK: notifications before events (owner: instead of calendar files)

    func wantsNotice(_ e: EventDTO) -> Bool {
        notifyIDs.contains(e.id) || (notifyDoubles && e.kind == "double-shadow" && e.observable != "none")
    }

    func toggleNotice(_ e: EventDTO) {
        if notifyIDs.contains(e.id) { notifyIDs.remove(e.id) } else { notifyIDs.insert(e.id) }
        scheduleNotifications()
    }

    /// Local notifications `notifyLeadMin` minutes before each chosen event (and every observable
    /// double shadow transit); earlier ones of ours are replaced. None in automated runs.
    func scheduleNotifications() {
        guard !AppModel.automated, let evs = events?.events else { return }
        let lead = TimeInterval(notifyLeadMin * 60)
        let wanted = evs.filter { wantsNotice($0) && ($0.startDate ?? .distantPast).addingTimeInterval(-lead) > Date() }
        let c = UNUserNotificationCenter.current()
        c.getPendingNotificationRequests { pending in
            let ours = pending.map(\.identifier).filter { $0.hasPrefix("derot.event.") }
            c.removePendingNotificationRequests(withIdentifiers: ours)
            guard !wanted.isEmpty else { return }
            c.requestAuthorization(options: [.alert, .sound]) { ok, _ in
                guard ok else { return }
                for e in wanted {
                    guard let at = e.startDate?.addingTimeInterval(-lead) else { continue }
                    let content = UNMutableNotificationContent()
                    content.title = "\(e.title) in \(lead / 60 < 60 ? "\(Int(lead / 60)) min" : "\(Int(lead / 3600)) h")"
                    let alt = e.start.planetAltDeg.map { String(format: ", altitude %.0f°", $0) } ?? ""
                    content.body = "\(String(e.start.time.dropFirst(11).prefix(5))) UT\(alt)"
                    content.sound = .default
                    let comps = Calendar(identifier: .gregorian).dateComponents(in: TimeZone(identifier: "UTC")!, from: at)
                    let trigger = UNCalendarNotificationTrigger(dateMatching: comps, repeats: false)
                    c.add(UNNotificationRequest(identifier: "derot.event.\(e.id)", content: content, trigger: trigger))
                }
            }
        }
    }
}

// MARK: - views

/// Sidebar: the events of the coming nights, by night; click one to show it.
struct EventsSection: View {
    @Environment(EphemerisStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Section {
            HStack {
                Picker("Nights", selection: Binding(get: { store.eventNights }, set: { n in Task { await store.setNights(n) } })) {
                    Text("7 nights").tag(7); Text("30 nights").tag(30); Text("90 nights").tag(90)
                }
                .labelsHidden()
                .hint("How many nights from the shown one")
                Menu {
                    ForEach(Self.kinds(store.planet), id: \.0) { k, label in
                        Toggle(label, isOn: Binding(get: { store.eventKinds.contains(k) },
                                                    set: { on in if on { store.eventKinds.insert(k) } else { store.eventKinds.remove(k) } }))
                    }
                    Divider()
                    Toggle("Only what can be seen", isOn: $store.observableOnly)
                    Toggle("Notify me of double shadow transits", isOn: Binding(
                        get: { store.notifyDoubles }, set: { store.notifyDoubles = $0; store.scheduleNotifications() }))
                    Picker("Notify before", selection: Binding(
                        get: { store.notifyLeadMin }, set: { store.notifyLeadMin = $0; store.scheduleNotifications() })) {
                        Text("15 min").tag(15); Text("30 min").tag(30); Text("1 hour").tag(60); Text("2 hours").tag(120)
                    }
                } label: { Label("Show", systemImage: "line.3.horizontal.decrease.circle") }
                .menuStyle(.borderlessButton).fixedSize()
                .hint("Which events, and notifications")
                if store.eventsBusy { ProgressView().controlSize(.mini) }
            }
            if let e = store.eventsError { Text(e).font(.caption).foregroundStyle(Theme.err) }
            if let why = emptyReason { Text(why).foregroundStyle(.secondary) }
            if let g = store.events?.grs, store.planet == "jupiter", store.eventKinds.contains("grs") {
                Text(String(format: "GRS at L2 %.0f° on %@, %+.2f°/month", g.grsLonIi, g.grsEpoch, g.grsDriftDegPerMonth))
                    .font(.caption).foregroundStyle(.secondary)
                    .hint(g.grsSource + (g.isDefault ? " (default; set your own in config.toml [jupiter])" : ""))
                if let c = g.grsChecked, let d = PlannerTime.day.date(from: c) {
                    let old = Date().timeIntervalSince(d) > 90 * 86400
                    Text("Last checked \(c)" + (old ? ": the GRS may have drifted, check it again" : ""))
                        .font(.caption).foregroundStyle(old ? Theme.run : Theme.muted)
                }
            }
        } header: {
            Text("Events")
        }
        let groups = Dictionary(grouping: store.shownEvents, by: \.night)
        ForEach(groups.keys.sorted(), id: \.self) { n in
            Section(nightTitle(n)) {
                ForEach(groups[n] ?? []) { e in EventRow(event: e) }
            }
        }
    }

    /// Why the list is empty, in the Events section itself (no card of its own; audit F4).
    private var emptyReason: String? {
        guard let ev = store.events, store.shownEvents.isEmpty else { return nil }
        let n = "the next \(ev.nights) nights"
        let all = ev.events
        if all.isEmpty { return "No events in \(n)." }
        let kinds = all.filter { store.eventKinds.contains($0.kind) }
        if kinds.isEmpty { return "None of the chosen kinds in \(n) (Show)." }
        return "Nothing observable in \(n) (\(kinds.count) hidden: Show → Only what can be seen)."
    }

    static func kinds(_ planet: String) -> [(String, String)] {
        var out = [("transit", "Transits"), ("shadow", "Shadow transits"), ("double-shadow", "Double shadows"),
                   ("occultation", "Occultations"), ("eclipse", "Eclipses")]
        if planet == "jupiter" {
            out += [("grs", "GRS on the CM"), ("mutual-occultation", "Moon occults moon"), ("mutual-eclipse", "Moon eclipses moon")]
        }
        if planet == "saturn" { out += [("ring-occultation", "Behind the rings"), ("ring-shadow", "Shadows on the rings")] }
        return out
    }

    private func nightTitle(_ n: String) -> String {
        guard let d = PlannerTime.day.date(from: n) else { return n }
        let f = DateFormatter()
        f.timeZone = TimeZone(identifier: "UTC")
        f.locale = Locale(identifier: "en_US_POSIX")   // the app is in English
        f.dateFormat = "EEE d MMM"
        return "Night of " + f.string(from: d)
    }
}

struct EventRow: View {
    let event: EventDTO
    @Environment(EphemerisStore.self) private var store

    var body: some View {
        let e = event
        let selected = store.selectedEvent == e.id
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: e.symbol).foregroundStyle(EventTint.color(e)).frame(width: 16)
            VStack(alignment: .leading, spacing: 2) {
                Text(e.title).font(.callout.weight(selected ? .semibold : .regular)).lineLimit(2)
                    .foregroundStyle(selected ? Theme.astro : Theme.ink)
                Text(span(e)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                if let a = e.start.planetAltDeg {
                    let b = e.end.planetAltDeg ?? a
                    Text(e.kind == "grs" ? String(format: "altitude %.0f°", a) : String(format: "altitude %.0f° → %.0f°", a, b))
                        .font(.caption2).foregroundStyle(.secondary)
                }
                if selected, e.kind != "grs", e.minutes >= 5, let a = e.startDate, let m = e.mid, let b = e.endDate {
                    HStack(spacing: 4) {
                        ForEach([("Start", a), ("Middle", m), ("End", b)], id: \.0) { name, t in
                            Button(name) { store.cursor = t; store.scheduleMoment() }
                                .hint("\(PlannerTime.hm(t)) UT · \(PlannerTime.hm(t, local: true))")
                        }
                    }
                    .buttonStyle(.glass).tint(nil).controlSize(.mini).padding(.top, 2)
                }
            }
            Spacer(minLength: 0)
            Button { store.toggleNotice(e) } label: {
                Image(systemName: store.wantsNotice(e) ? "bell.fill" : "bell")
            }
            .buttonStyle(.plain)
            .foregroundStyle(store.wantsNotice(e) ? Theme.ink : Theme.muted)
            .hint(store.wantsNotice(e) ? "A notification \(store.notifyLeadMin) min before (click to stop)" : "Notify me \(store.notifyLeadMin) min before")
        }
        .contentShape(Rectangle())
        .onTapGesture { Task { await store.showEvent(e) } }
        .opacity(e.observable == "none" ? 0.55 : 1)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    /// "20:45 – 23:35 UT · 21:45 – 00:35"; ends that cannot be seen in parentheses, hidden ones in brackets.
    private func span(_ e: EventDTO) -> String {
        func t(_ x: EventEndDTO, _ f: DateFormatter) -> String {
            guard let d = PlannerTime.date(x.time) else { return "?" }
            let s = f.string(from: d)
            return x.hidden ? "[\(s)]" : x.observable == false ? "(\(s))" : s
        }
        if e.kind == "grs" {
            return "\(t(e.start, PlannerTime.utHM)) UT · \(t(e.start, PlannerTime.localHM))"
        }
        return "\(t(e.start, PlannerTime.utHM))–\(t(e.end, PlannerTime.utHM)) UT · \(t(e.start, PlannerTime.localHM))–\(t(e.end, PlannerTime.localHM))"
    }
}
