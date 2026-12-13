import AppKit
import SwiftUI

struct EphemTable: Decodable, Sendable { let columns: [String]; let rows: [[JSONValue]] }
struct EphemResponse: Decodable, Sendable { let geometry: EphemTable; let moons: EphemTable; let note: String }
struct EphemDefaults: Decodable, Sendable { let planets: [String]; let planet: String; let step: String; let site: String; let note: String }

struct EphemRow: Identifiable, Sendable { let id: Int; let cells: [JSONValue] }

/// Sorts rows by one column: numbers numerically, text alphabetically, blanks last.
struct ColumnComparator: SortComparator, Hashable {
    var column: Int
    var order: SortOrder = .forward
    func compare(_ a: EphemRow, _ b: EphemRow) -> ComparisonResult {
        let x = a.cells[column], y = b.cells[column]
        let r: ComparisonResult
        switch (x.double, y.double) {
        case let (p?, q?): r = p < q ? .orderedAscending : (p > q ? .orderedDescending : .orderedSame)
        case (_?, nil): r = .orderedAscending
        case (nil, _?): r = .orderedDescending
        default: r = x.display.localizedStandardCompare(y.display)
        }
        return order == .forward ? r : (r == .orderedAscending ? .orderedDescending : r == .orderedDescending ? .orderedAscending : .orderedSame)
    }
}

@MainActor @Observable
final class EphemerisStore {
    let service: DerotService
    var planets: [String] = ["mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune"]
    var planet = "saturn"
    var start = Date()
    var end = Date().addingTimeInterval(3600)
    var step = "10m"
    var site = "geo"
    var moons = true
    var note = "De/Ds planetocentric · P from true-of-date north · times UT"
    var which = 0  // 0 geometry, 1 moons
    var geometry: (cols: [String], rows: [EphemRow]) = ([], [])
    var moonTable: (cols: [String], rows: [EphemRow]) = ([], [])
    var sort: [ColumnComparator] = [] { didSet { resort() } }
    var busy = false
    var error: String?
    private var loadedDefaults = false

    // Night planner (EphemerisPlanner.swift)
    var mode = UserDefaults.standard.string(forKey: "ephemeris.mode") ?? "planner" {
        didSet { UserDefaults.standard.set(mode, forKey: "ephemeris.mode") }
    }
    /// The night's evening date (a UTC calendar day; the service decides the night's span).
    var night = Date()
    /// "default" = Settings → Site; the self-test sets one.
    var plannerSite = "default"
    var plan: NightPlanDTO?
    var moment: MomentDTO?
    var cursor = Date()
    var plannerBusy = false
    var plannerError: String?
    var loadedNightKey = ""
    var momentTask: Task<Void, Never>?
    // the disc at the moment (E2): simulated with no image, cached by the service
    var orientation = UserDefaults.standard.string(forKey: "ephemeris.orientation") ?? "axis" {
        didSet { UserDefaults.standard.set(orientation, forKey: "ephemeris.orientation"); scheduleMoment() }
    }
    var disc: SimMomentReply?
    var discImage: NSImage?
    var discError: String?
    var discBusy = false
    @ObservationIgnored var discKey = ""
    var discFetching: String?   // a reference map downloading for the disc
    @ObservationIgnored var sessionRoot: () -> String? = { nil }
    // events of the nights from the shown one (E3)
    var events: EventsDTO?
    var eventsBusy = false
    var eventsError: String?
    @ObservationIgnored var eventsKey = ""
    var eventNights = UserDefaults.standard.object(forKey: "ephemeris.eventNights") as? Int ?? 30 {
        didSet { UserDefaults.standard.set(eventNights, forKey: "ephemeris.eventNights") }
    }
    var eventKinds: Set<String> = {
        var k = Set((UserDefaults.standard.string(forKey: "ephemeris.eventKinds")
            ?? "transit,shadow,occultation,eclipse,double-shadow,grs").split(separator: ",").map(String.init))
        // kinds added later are shown once (E4 rings, E5 mutual events); the set is saved again,
        // since didSet does not run for the initial value
        let d = UserDefaults.standard
        for (flag, new) in [("ephemeris.eventKinds.rings", ["ring-occultation", "ring-shadow"]),
                            ("ephemeris.eventKinds.mutual", ["mutual-occultation", "mutual-eclipse"])]
        where !d.bool(forKey: flag) {
            k.formUnion(new)
            d.set(k.sorted().joined(separator: ","), forKey: "ephemeris.eventKinds")
            d.set(true, forKey: flag)
        }
        return k
    }() {
        didSet { UserDefaults.standard.set(eventKinds.sorted().joined(separator: ","), forKey: "ephemeris.eventKinds") }
    }
    var observableOnly = UserDefaults.standard.object(forKey: "ephemeris.observableOnly") as? Bool ?? true {
        didSet { UserDefaults.standard.set(observableOnly, forKey: "ephemeris.observableOnly") }
    }
    var notifyIDs: Set<String> = Set(UserDefaults.standard.stringArray(forKey: "ephemeris.notify") ?? []) {
        didSet { UserDefaults.standard.set(Array(notifyIDs), forKey: "ephemeris.notify") }
    }
    var notifyDoubles = UserDefaults.standard.object(forKey: "ephemeris.notifyDoubles") as? Bool ?? true {
        didSet { UserDefaults.standard.set(notifyDoubles, forKey: "ephemeris.notifyDoubles") }
    }
    var notifyLeadMin = UserDefaults.standard.object(forKey: "ephemeris.notifyLead") as? Int ?? 30 {
        didSet { UserDefaults.standard.set(notifyLeadMin, forKey: "ephemeris.notifyLead") }
    }
    var selectedEvent: String?
    // the moon strip of the shown night (E4)
    var strip: StripDTO?
    @ObservationIgnored var stripKey = ""
    // the season strip around the shown night (E6)
    var season: SeasonDTO?
    @ObservationIgnored var seasonKey = ""

    init(service: DerotService) { self.service = service }

    var current: (cols: [String], rows: [EphemRow]) { which == 0 ? geometry : moonTable }

    func loadDefaults() async {
        guard !loadedDefaults else { return }
        loadedDefaults = true
        if let d: EphemDefaults = try? await service.getJSON("api/ephem/defaults", snake: false) {
            planets = d.planets; planet = d.planet; step = d.step; site = d.site; note = d.note
        }
    }

    static func iso(_ d: Date) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withFullDate, .withTime, .withColonSeparatorInTime, .withDashSeparatorInDate]
        f.timeZone = TimeZone(identifier: "UTC")
        return f.string(from: d)
    }

    var query: [String: String] {
        ["planet": planet, "start": Self.iso(start), "end": Self.iso(end), "step": step,
         "site": site, "moons": moons ? "1" : "0"]
    }

    func compute() async {
        busy = true
        defer { busy = false }
        do {
            let r: EphemResponse = try await service.getJSON("api/ephem", query, snake: false)
            geometry = (r.geometry.columns, r.geometry.rows.enumerated().map { EphemRow(id: $0.offset, cells: $0.element) })
            moonTable = (r.moons.columns, r.moons.rows.enumerated().map { EphemRow(id: $0.offset, cells: $0.element) })
            note = r.note
            sort = []
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func resort() {
        guard let first = sort.first else { return }
        if which == 0 { geometry.rows.sort(using: first) } else { moonTable.rows.sort(using: first) }
    }

    func exportCSV() async {
        guard !current.rows.isEmpty, let path = chooseSave(name: "ephemeris.csv", types: ["csv"]) else { return }
        do {
            var q = query
            q["format"] = "csv"
            q["table"] = which == 0 ? "geometry" : "moons"
            let data = try await service.getData("api/ephem", q)
            try data.write(to: URL(fileURLWithPath: path))
        } catch { self.error = error.localizedDescription }
    }

    func tsv(_ ids: Set<Int>) -> String {
        let c = current
        let rows = c.rows.filter { ids.contains($0.id) }
        return ([c.cols.joined(separator: "\t")] + rows.map { $0.cells.map(\.display).joined(separator: "\t") })
            .joined(separator: "\n")
    }
}

struct EphemerisView: View {
    @Environment(EphemerisStore.self) private var store
    @State private var selection = Set<Int>()

    /// Readable headers with units for the service's column keys (ux-audit-2 I11); unknown keys as they come.
    static func label(_ key: String) -> String {
        let fixed: [String: String] = [
            "utc": "Time (UT)", "P": "P (°)", "De": "De (°)", "De (graphic)": "De graphic (°)", "Ds": "Ds (°)",
            "diam eq\"": "Diameter eq. (″)", "diam pol\"": "Diameter pol. (″)", "phase": "Phase (°)",
            "illum": "Illuminated", "limb PA": "Bright limb PA (°)", "dist AU": "Distance (AU)",
            "light min": "Light time (min)", "ring B": "Ring B (°)", "ring B'": "Ring B′ (°)",
            "ring A a\"": "Ring A a (″)", "ring A b\"": "Ring A b (″)",
            "moon": "Moon", "east\"": "East (″)", "north\"": "North (″)", "x (R)": "x (radii)", "y (R)": "y (radii)",
            "state": "State", "shadow x": "Shadow x (radii)", "shadow y": "Shadow y (radii)",
        ]
        if let f = fixed[key] { return f }
        if key.hasPrefix("CM") { return key + " (°)" }
        return key
    }

    var body: some View {
        @Bindable var store = store
        Group {
            if store.mode == "planner" { planner } else { table }
        }
        .navigationTitle("Ephemeris")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            if store.mode == "table" {
                ToolbarItem(placement: .primaryAction) {
                    Picker("Table", selection: $store.which) {
                        Text("Geometry").tag(0)
                        Text("Moons").tag(1)
                    }
                    .pickerStyle(.segmented)
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { Task { await store.exportCSV() } } label: { Label("Export CSV", systemImage: "square.and.arrow.up") }
                        .disabled(store.current.rows.isEmpty)
                        .hint("Export the shown table as CSV")
                }
            } else {
                ToolbarItem(placement: .primaryAction) {
                    Picker("Orientation", selection: $store.orientation) {
                        Text("Axis up").tag("axis")
                        Text("Sky").tag("sky")
                        Text("Camera").tag("camera")
                    }
                    .pickerStyle(.segmented)
                    .hint("Disc orientation. Axis up: the planet's north up, as maps. Sky: north up, east left. Camera: as the open session's measured images")
                }
                ToolbarItemGroup(placement: .primaryAction) {
                    Button { store.moveCursor(minutes: -15) } label: { Label("Earlier", systemImage: "backward") }
                        .keyboardShortcut(.leftArrow, modifiers: .command)
                        .hint("Moment 15 minutes earlier (⌘←)")
                    Button {
                        Task {
                            if !(store.nightRange?.contains(Date()) ?? false) { await store.loadNight(force: true, tonight: true) }
                            store.cursor = Date(); store.scheduleMoment()
                        }
                    } label: { Label("Now", systemImage: "clock") }
                        .hint("Tonight, at this moment")
                    Button { store.moveCursor(minutes: 15) } label: { Label("Later", systemImage: "forward") }
                        .keyboardShortcut(.rightArrow, modifiers: .command)
                        .hint("Moment 15 minutes later (⌘→)")
                }
            }
        }
        .task { await store.loadDefaults() }
        .task(id: store.mode) { if store.mode == "planner" { await store.loadNight(tonight: store.loadedNightKey.isEmpty) } }
    }

    /// Planner | Table at the top of the left panel (owner, 2026-12-13: view switches live there).
    private var modeSwitch: some View {
        @Bindable var store = store
        return Picker("View", selection: $store.mode) {
            Text("Planner").tag("planner")
            Text("Table").tag("table")
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .hint("Planner: one night at your site. Table: geometry and moons over any time range.")
    }

    private var planner: some View {
        NavigationSplitView {
            PlannerSidebar().sidebarTop { modeSwitch }.sidebarColumn()
        } detail: {
            PlannerStage()
                .viewBar(.ephemeris)
                .inspector(isPresented: .constant(true)) { MomentInspector().inspectorColumn() }
        }
        .navigationSubtitle(store.plan?.night.map { "\(store.planet.capitalized) · night of \($0)" } ?? store.planet.capitalized)
    }

    private var table: some View {
        @Bindable var store = store
        return NavigationSplitView {
            Form {
                Section("Target") {
                    Picker("Planet", selection: $store.planet) {
                        ForEach(store.planets, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                }
                Section("Time (UT)") {
                    DatePicker("From", selection: $store.start, displayedComponents: [.date, .hourAndMinute])
                    DatePicker("To", selection: $store.end, displayedComponents: [.date, .hourAndMinute])
                    TextField("Step", text: $store.step, prompt: Text("10m"))
                        .hint("30s, 10m, 1h, 1d")
                }
                .environment(\.timeZone, TimeZone(identifier: "UTC")!)
                Section("Observer") {
                    TextField("Site", text: $store.site, prompt: Text("geo"))
                        .hint("lat,lon[,elevation_m] (east longitude +), or 'geo' for geocentre")
                    Toggle("Moons", isOn: $store.moons)
                }
                Section {
                    Button { Task { await store.compute() } } label: {
                        Label(store.busy ? "Computing…" : "Compute", systemImage: "function").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.glassProminent).tint(Theme.astro)
                    .keyboardShortcut(.return, modifiers: .command)
                    .disabled(store.busy)
                }
            }
            .formStyle(.grouped)
            .sidebarTop { modeSwitch }
            .sidebarColumn()
        } detail: {
            VStack(spacing: 0) {
                let c = store.current
                // the planet column repeats the title on every row: shown in the title only (CSV keeps it)
                let shown = Array(c.cols.enumerated()).filter { $0.element != "planet" }
                Table(c.rows, selection: $selection, sortOrder: $store.sort) {
                    TableColumnForEach(shown, id: \.offset) { i, name in
                        TableColumn(Self.label(name), sortUsing: ColumnComparator(column: i)) { (row: EphemRow) in
                            Text(name == "utc" ? row.cells[i].display.replacingOccurrences(of: "T", with: " ") : row.cells[i].display)
                                .monospacedDigit()
                                .frame(maxWidth: .infinity, alignment: row.cells[i].double != nil ? .trailing : .leading)
                        }
                        .width(min: 60, ideal: name == "utc" ? 150 : 90)
                    }
                }
                .id("\(store.which)-\(c.cols.count)")
                .onCopyCommand { [NSItemProvider(object: store.tsv(selection) as NSString)] }
                .overlay {
                    if c.rows.isEmpty {
                        ContentUnavailableView("No ephemeris yet", systemImage: "globe.americas",
                                               description: Text(store.error ?? "Pick a planet and a time range, then Compute (⌘↩)."))
                    }
                }
                Text(store.note).font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(8)
            }
            .overlay(alignment: .top) {
                if let e = store.error, !store.current.rows.isEmpty { ErrorBanner(text: e) { store.error = nil } }
            }
            .viewBar(.ephemeris)
        }
        .navigationSubtitle("\(store.planet.capitalized) · \(store.current.rows.count) rows")
    }
}
