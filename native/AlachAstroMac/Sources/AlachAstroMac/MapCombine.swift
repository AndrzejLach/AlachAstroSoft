import AppKit
import SwiftUI

// MARK: - models (derot.service.combine_api)

struct CombineNight: Decodable, Identifiable, Hashable, Sendable {
    let id: String; let folder: String; let family: String; let date: String
    let first: String; let last: String; let stacks: Int; let leftOut: [String]
    let unmeasured: Int; let coveragePct: Double; let seen: String; let suggested: Bool

    var folderName: String { URL(fileURLWithPath: folder).lastPathComponent }
    var ut: String { "\(first.dropFirst(11).prefix(5))–\(last.dropFirst(11).prefix(5))" }
    var seenBits: [Bool] { seen.map { $0 == "1" } }
    var day: Int { Self.dayNumber(date) }

    static func dayNumber(_ date: String) -> Int {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        f.timeZone = TimeZone(identifier: "UTC")
        return Int((f.date(from: date)?.timeIntervalSince1970 ?? 0) / 86400)
    }
}

struct CombineSuggestion: Decodable, Sendable {
    let ids: [String]; let coveragePct: Double; let spanDays: Int; let stacks: Int; let reached: Bool
}

struct CombineScan: Decodable, Sendable {
    let planet: String; let system: String; let nights: [CombineNight]
    let suggestion: CombineSuggestion; let defaultOut: String; let notes: [String]
}

struct SessionsTableDTO: Decodable, Sendable {
    let title: String; let text: String; let markdown: String; let html: String
    let nights: Int; let stacks: Int; let files: [String]
}

// MARK: - store

/// Combine nights into one map: find the nights under some folders, suggest the shortest run
/// with full longitude coverage, build the combined folder and its map (derot map-combine).
@MainActor @Observable
final class CombineStore {
    let service: DerotService
    static let planets = ["auto", "mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune"]

    var roots: [String] = UserDefaults.standard.stringArray(forKey: "combine.roots") ?? [] {
        didSet { UserDefaults.standard.set(roots, forKey: "combine.roots") }
    }
    var planet = UserDefaults.standard.string(forKey: "combine.planet") ?? "auto" {
        didSet { UserDefaults.standard.set(planet, forKey: "combine.planet") }
    }
    var target = 99.0
    var measure = false
    var scan: CombineScan?
    var chosen: Set<String> = []
    var out = ""
    var status = "Add the folders that hold your nights (a month, a season or a year), then Find nights."
    var error: String?
    var job: JobState?

    init(service: DerotService) { self.service = service }

    var running: Bool { job?.running ?? false }
    var nights: [CombineNight] { scan?.nights ?? [] }
    var picked: [CombineNight] { nights.filter { chosen.contains($0.id) } }

    var union: [Bool] {
        var u = [Bool](repeating: false, count: 360)
        for n in picked { for (i, b) in n.seenBits.enumerated() where b && i < 360 { u[i] = true } }
        return u
    }
    var coveragePct: Double { Double(union.filter { $0 }.count) / 3.6 }
    var spanDays: Int { (picked.map(\.day).max() ?? 0) - (picked.map(\.day).min() ?? 0) }
    var stacks: Int { picked.map(\.stacks).reduce(0, +) }

    private var params: [String: JSONValue] {
        ["roots": .array(roots.map { .string($0) }), "planet": .string(planet),
         "coverage": .number(target), "measure": .bool(measure)]
    }

    func addRoot() {
        guard let p = chooseFolder(prompt: "Add") else { return }
        if !roots.contains(p) { roots.append(p) }
    }

    func findNights() async {
        guard !roots.isEmpty, !running else { return }
        let j = JobState(title: measure ? "Measuring and finding nights" : "Finding nights")
        job = j
        error = nil
        do {
            try await service.runJob("combine-scan", params: params, into: j)
            if j.finished == "done", let r = j.raw {
                let dec = JSONDecoder()
                dec.keyDecodingStrategy = .convertFromSnakeCase
                let s = try dec.decode(CombineScan.self, from: JSONEncoder().encode(r))
                scan = s
                chosen = Set(s.suggestion.ids)
                out = s.defaultOut
                let sg = s.suggestion
                status = "\(s.nights.count) nights of \(s.planet.capitalized). Suggested: \(sg.ids.count) nights over " +
                    "\(sg.spanDays) days, \(fmtPct(sg.coveragePct)) % of longitudes" +
                    (sg.reached ? "" : " (the most these nights can give)")
            } else if j.finished == "error" {
                error = j.text
            }
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func useSuggestion() { if let s = scan { chosen = Set(s.suggestion.ids) } }

    /// Build the folder and the map, then open it in the Derotate tab with the map on the stage.
    func create(into store: DerotateStore) async -> Bool {
        guard !picked.isEmpty, !running else { return false }
        let j = JobState(title: "Combined map")
        job = j
        error = nil
        let proj = ["cyl", "north", "south"].filter { store.mapProj.contains($0) }.joined(separator: ",")
        var p = params
        p["ids"] = .array(picked.map { .string($0.id) })
        p["out"] = .string(out)
        p["system"] = .string(scan?.system ?? "")
        p["proj"] = .string(proj.isEmpty ? "cyl,north,south" : proj)
        p["res"] = .number(store.mapRes)
        do {
            try await service.runJob("combine", params: p, into: j)
            if j.finished == "done", let r = j.raw, let folder = r["folder"]?.string {
                if job === j { job = nil }
                await store.openCombined(folder: folder, result: r)
                return true
            }
            if j.finished == "error" { error = j.text }
            if job === j { job = nil }
        } catch { self.error = error.localizedDescription; job = nil }
        return false
    }

    func cancel() {
        guard let j = job, j.running, !j.id.isEmpty else { return }
        Task { try? await service.cancelJob(j.id) }
    }
}

func fmtPct(_ v: Double) -> String { v.formatted(.number.precision(.fractionLength(0...1))) }

// MARK: - Derotate store: open a combined folder, copy the sessions table

extension DerotateStore {
    func openCombined(folder: String, result r: JSONValue) async {
        await open(folder)
        let files = r["files"]?.array.compactMap(\.string) ?? []
        mapTif = r["map"]?.string
        mapCoverage = files.first { $0.hasSuffix("_coverage.png") }
        mapOutDir = r["out_dir"]?.string
        mapShown = nil
        mapOnStage = "cyl"
        mapPreviews = [:]
        await refreshMapVersion()
        let pct = r["covered_pct"]?.double ?? 0
        mapStatus = "\(r["nights"]?.int ?? 0) nights · \(r["frames"]?.int ?? 0) stacks · system " +
            "\(r["system"]?.string ?? system) · \(fmtPct(pct)) % of longitudes seen"
    }

    /// The map's sessions table on the clipboard: HTML (pastes as a table into forums and
    /// editors) with the plain-text table as the fallback.
    func copySessions() async {
        guard let tif = mapShown ?? mapTif else { return }
        do {
            let t: SessionsTableDTO = try await service.postJSON("api/map/sessions", ["map": .string(tif)])
            let pb = NSPasteboard.general
            pb.clearContents()
            let page = "<html><head><meta charset=\"utf-8\"></head><body>\(t.html)</body></html>"
            pb.setString(page, forType: .html)
            pb.setString(t.text, forType: .string)
            mapStatus = "Copied the sessions table (\(t.nights) nights, \(t.stacks) stacks): paste it into a post. Also saved beside the map as _sessions.md/.txt/.csv/.html."
        } catch { self.error = error.localizedDescription }
    }
}

// MARK: - views

/// 360 one-degree cells: seen longitudes in the accent colour.
struct CoverageBar: View {
    let bits: [Bool]
    var height: CGFloat = 10

    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(.secondary.opacity(0.18)))
            let w = size.width / CGFloat(max(bits.count, 1))
            var i = 0
            while i < bits.count {
                guard bits[i] else { i += 1; continue }
                var j = i
                while j < bits.count && bits[j] { j += 1 }
                ctx.fill(Path(CGRect(x: CGFloat(i) * w, y: 0, width: CGFloat(j - i) * w, height: size.height)),
                         with: .color(Theme.ink.opacity(0.7)))
                i = j
            }
        }
        .frame(height: height)
        .clipShape(.rect(cornerRadius: 2))
        .hint("Longitudes 0° to 360°: the coloured part is seen")
    }
}

struct CombineSheet: View {
    @Environment(DerotateStore.self) private var store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let c = store.combine
        @Bindable var cb = c
        VStack(alignment: .leading, spacing: 14) {
            Text("Combine nights into one map").font(.title2.weight(.semibold))
            Text("A night shows about half of the planet. This finds your nights, suggests the shortest run of nights that sees every longitude (spots drift, so fewer days give a sharper map), and builds one session folder of links to their stacks – your folders are not changed.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            GroupBox("Search in") {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(c.roots, id: \.self) { r in
                        HStack {
                            Image(systemName: "folder").foregroundStyle(.secondary)
                            Text(r).lineLimit(1).truncationMode(.middle)
                            Spacer()
                            Button { c.roots.removeAll { $0 == r } } label: { Image(systemName: "minus.circle").accessibilityLabel("Remove folder") }
                                .buttonStyle(.borderless)
                        }
                    }
                    HStack {
                        Button("Add folder…", systemImage: "plus") { c.addRoot() }
                        Spacer()
                        Picker("Planet", selection: $cb.planet) {
                            ForEach(CombineStore.planets, id: \.self) { Text($0 == "auto" ? "Any (only one)" : $0.capitalized).tag($0) }
                        }
                        .frame(width: 200)
                        Stepper("Coverage \(Int(c.target)) %", value: $cb.target, in: 80...100, step: 1).frame(width: 160)
                        Toggle("Measure missing nights", isOn: $cb.measure)
                            .hint("Measure stacks that have no measurement yet (sidecars go to each night's measurements/ folder, as in the Measure tab)")
                        Button("Find nights") { Task { await c.findNights() } }
                            .buttonStyle(.glassProminent).tint(Theme.astro)
                            .disabled(c.roots.isEmpty || c.running)
                    }
                }
                .padding(4)
            }
            if !c.nights.isEmpty {
                Table(c.nights) {
                    TableColumn("") { n in
                        Toggle("", isOn: Binding(get: { c.chosen.contains(n.id) },
                                                 set: { on in if on { c.chosen.insert(n.id) } else { c.chosen.remove(n.id) } }))
                            .labelsHidden().toggleStyle(.checkbox)
                    }
                    .width(24)
                    TableColumn("Night") { n in
                        HStack(spacing: 4) {
                            Text(n.date).monospacedDigit()
                            if n.suggested { Image(systemName: "star.fill").font(.caption2).foregroundStyle(.secondary).hint("Suggested") }
                        }
                    }
                    .width(110)
                    TableColumn("Folder") { n in
                        Text(n.folderName + (n.family.isEmpty ? "" : " · \(n.family)")).foregroundStyle(.secondary).lineLimit(1)
                            .hint(n.folder)
                    }
                    TableColumn("Stacks") { n in
                        Text("\(n.stacks)").monospacedDigit()
                            .hint(n.leftOut.isEmpty && n.unmeasured == 0 ? "" :
                                  (n.leftOut + (n.unmeasured > 0 ? ["\(n.unmeasured) not measured"] : [])).joined(separator: "\n"))
                    }
                    .width(50)
                    TableColumn("UT") { n in Text(n.ut).monospacedDigit() }.width(90)
                    TableColumn("Longitudes seen") { n in
                        HStack { CoverageBar(bits: n.seenBits); Text("\(fmtPct(n.coveragePct)) %").monospacedDigit().frame(width: 44, alignment: .trailing) }
                    }
                    .width(min: 200)
                }
                // as tall as its rows (no empty rows), scrolling past 7 nights
                .frame(height: min(7, CGFloat(c.nights.count)) * 24 + 32)
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text("\(c.picked.count) nights over \(c.spanDays) days · \(c.stacks) stacks · \(fmtPct(c.coveragePct)) % of longitudes")
                            .font(.callout.weight(.medium))
                        Spacer()
                        Button("Use suggestion") { c.useSuggestion() }.disabled(c.scan == nil)
                        Button("All") { c.chosen = Set(c.nights.map(\.id)) }
                        Button("None") { c.chosen = [] }
                    }
                    CoverageBar(bits: c.union, height: 14)
                }
                HStack {
                    Text("Folder").foregroundStyle(.secondary)
                    TextField("Combined folder", text: $cb.out).textFieldStyle(.roundedBorder)
                    Button("Choose…") {
                        if let p = chooseFolder(prompt: "Choose") {
                            let name = URL(fileURLWithPath: c.out).lastPathComponent
                            c.out = URL(fileURLWithPath: p).appendingPathComponent(name).path
                        }
                    }
                }
            }
            if let n = c.scan?.notes, !n.isEmpty {
                DisclosureGroup("Notes (\(n.count))") {
                    ScrollView { Text(n.joined(separator: "\n")).font(.caption).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                        .frame(maxHeight: 80)
                }
                .font(.caption)
            }
            if let e = c.error { Label(e, systemImage: "exclamationmark.triangle").foregroundStyle(Theme.err).font(.callout) }
            HStack {
                if let j = c.job { JobProgressView(job: j) { c.cancel() } } else {
                    Text(c.status).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Create map") {
                    Task { if await c.create(into: store) { dismiss() } }
                }
                .buttonStyle(.glassProminent).tint(Theme.astro)
                .keyboardShortcut(.defaultAction)
                .disabled(c.picked.isEmpty || c.running || c.out.isEmpty)
                .hint("Build the combined folder and its map (projections and resolution from the Map section), then open it here")
            }
        }
        .padding(20)
        // the sheet is as tall as what it shows (a fixed 640 pt cut off the title and the progress)
        .frame(width: 900)
        .fixedSize(horizontal: false, vertical: true)
    }
}

// MARK: - Settings → Site: photo links in sessions tables

struct GalleryLink: Decodable, Sendable { let link: String }

struct PhotoLinkSection: View {
    @Environment(AppModel.self) private var app
    @State private var link = ""
    @State private var saved = false
    @State private var error: String?

    var body: some View {
        Section {
            TextField("Link pattern", text: $link, prompt: Text("https://example.org/astro/#{date}-{planet}"))
            HStack {
                if let e = error { Label(e, systemImage: "exclamationmark.triangle").foregroundStyle(Theme.err).font(.caption) }
                Spacer()
                if saved { Label("Saved", systemImage: "checkmark").foregroundStyle(.secondary).font(.callout) }
                Button("Save link") { Task { await save() } }
            }
        } header: {
            Text("Photo links in sessions tables")
        } footer: {
            Text("A map's sessions table (Map → Copy sessions table, `derot map-sessions`) can link each night to its photo on your website. {date} is the night (YYYY-MM-DD), {planet} the planet in lower case; also {Planet}, {year}, {month}, {day}. Empty: no photo column.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .task {
            if let g: GalleryLink = try? await app.service.getJSON("api/gallery") { link = g.link }
        }
        .onChange(of: link) { saved = false }
    }

    private func save() async {
        do {
            let g: GalleryLink = try await app.service.postJSON("api/gallery", ["link": .string(link)])
            link = g.link; saved = true; error = nil
        } catch { self.error = error.localizedDescription }
    }
}
