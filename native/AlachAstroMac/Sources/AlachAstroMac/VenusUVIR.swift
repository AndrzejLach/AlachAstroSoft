import AppKit
import SwiftUI

// Venus UV + IR (V3, docs/design/venus-uvir.md): filter table + ghost before/after, filter chips,
// colour from UV + IR in the Derotate tab, and the UV / IR / colour maps. The work is done by the
// service (derot.service.uvir_api): filters-classify, deghost and compose jobs, map with uvir.

struct UvirRow: Identifiable, Hashable, Sendable {
    let tag: String
    let time: String
    let score: Double?
    let given: String?        // from derot.toml or the names
    let suggestion: String?
    let files: [String]
    var choice: String        // "UV" | "IR" | "-"
    var id: String { tag }
    var clock: String { String(time.split(separator: "T").last?.prefix(8) ?? "") }
}

struct GhostRow: Identifiable, Hashable, Sendable {
    let name: String; let path: String; let ok: Bool; let amp: Double
    let dx: Double; let dy: Double; let before: Double; let after: Double; let note: String
    var id: String { name }
}

@MainActor @Observable
final class UvirStore {
    let service: DerotService
    init(service: DerotService) { self.service = service }

    // what the folder holds (POST /api/uvir/status)
    var folder: String?
    var venus = false
    var layout = "none"        // none | untagged | tagged
    var root: String?
    var uvDir: String?
    var irDir: String?
    var deghosted = false
    var filters: [String: String] = [:]   // file name -> UV | IR
    var colour: [String] = []             // colour PNGs made so far
    var maps: [String] = []               // colour map TIFFs

    // the filter table
    var showFilters = false
    var stackFolder: String?   // the folder the table belongs to (untagged: the stacks' folder)
    var rows: [UvirRow] = []
    var ghosts: [GhostRow] = []
    var ghostSelection: String?
    var ghostImage: NSImage?
    var tableStatus = "Find the filter of every stack from the IR ghost, then check and save."
    var job: JobState?

    // colour mix (compose)
    var gIR = 0.5
    var brightnessUV = true
    var greyGlow = true
    var useProcessed = true
    var momentFromReference = false
    var colourStatus = "UV and IR derotated to one moment and frame, mixed R = IR, G = ½ IR + ½ UV, B = UV."
    var colourOutputs: [String] = []

    var running: Bool { job?.running ?? false }
    var tagged: Bool { layout == "tagged" }

    /// The folder the status was last read for (nil: not read, or the read failed).
    @ObservationIgnored private var loadedFor: String?

    /// A tab shown (again): read the status only for a new folder. This store's own jobs and the
    /// filter sheet call `refresh`, which always reads (docs/design/performance.md, step 3).
    func refreshIfNeeded(_ path: String?) async {
        if path == loadedFor && (path != nil || folder == nil) { return }
        await refresh(path)
    }

    func refresh(_ path: String?) async {
        folder = path
        loadedFor = nil
        guard let path else { reset(); return }
        guard let s: JSONValue = try? await service.postJSON("api/uvir/status", ["folder": .string(path)], snake: false) else {
            reset(); return
        }
        loadedFor = path
        venus = s["venus"]?.bool ?? false
        layout = s["layout"]?.string ?? "none"
        root = s["root"]?.string
        uvDir = s["uv_dir"]?.string
        irDir = s["ir_dir"]?.string
        deghosted = s["deghosted"]?.bool ?? false
        filters = (s["filters"]?.object ?? [:]).compactMapValues(\.string)
        colour = s["colour"]?.array.compactMap(\.string) ?? []
        maps = s["maps"]?.array.compactMap(\.string) ?? []
        if stackFolder == nil || layout == "untagged" { stackFolder = layout == "tagged" ? root : path }
    }

    private func reset() {
        venus = false; layout = "none"; root = nil; uvDir = nil; irDir = nil
        deghosted = false; filters = [:]; colour = []; maps = []
    }

    /// The folder whose stacks the table lists: the stacks' own folder (untagged) or the night root.
    var tableFolder: String? { tagged ? root : (stackFolder ?? folder) }

    // MARK: filter table

    func suggest() async {
        guard let f = tableFolder, !running else { return }
        let j = JobState(title: "Finding the filters")
        job = j
        do {
            try await service.runJob("filters-classify", params: ["folder": .string(f)], into: j)
            if j.finished == "done", let r = j.raw {
                rows = Self.rows(r)
                let uv = rows.filter { $0.choice == "UV" }.count, ir = rows.filter { $0.choice == "IR" }.count
                let unsure = rows.filter { $0.choice == "-" }.count
                tableStatus = "\(uv) UV, \(ir) IR" + (unsure > 0 ? ", \(unsure) unsure" : "")
                    + ". Check the table (the ghost score is the light beside the disc), then save."
            } else if j.finished == "error" {
                tableStatus = "Failed: \(j.text)"
            }
        } catch { tableStatus = error.localizedDescription }
        if job === j { job = nil }
    }

    static func rows(_ r: JSONValue) -> [UvirRow] {
        r["rows"]?.array.map { v in
            let given = v["filter"]?.string, sug = v["suggestion"]?.string
            return UvirRow(tag: v["tag"]?.string ?? "", time: v["time"]?.string ?? "",
                           score: v["score"]?.double, given: given, suggestion: sug,
                           files: v["files"]?.array.compactMap(\.string) ?? [],
                           choice: given ?? sug ?? "-")
        } ?? []
    }

    /// The tags already set (derot.toml, names): quick, no ghost scoring.
    func loadTable() async {
        guard let f = tableFolder,
              let r: JSONValue = try? await service.postJSON("api/uvir/filters/table", ["folder": .string(f)], snake: false)
        else { return }
        rows = Self.rows(r)
    }

    /// Store the table (derot.toml [filters]), split the folder, remove the ghost.
    func saveAndClean() async {
        guard let f = tableFolder, !rows.isEmpty, !running else { return }
        var assign: [String: JSONValue] = [:]
        for r in rows { assign[r.tag] = r.choice == "-" ? .null : .string(r.choice) }
        do {
            let _: JSONValue = try await service.postJSON(
                "api/uvir/filters/save", ["folder": .string(f), "assign": .object(assign)], snake: false)
        } catch { tableStatus = error.localizedDescription; return }
        await refresh(f)
        await clean()
    }

    func clean() async {
        guard let f = tableFolder, !running else { return }
        let j = JobState(title: "Removing the IR ghost")
        job = j
        do {
            try await service.runJob("deghost", params: ["folder": .string(f)], into: j)
            if j.finished == "done", let r = j.raw {
                tableStatus = "Ghost removed from \(r["cleaned"]?.int ?? 0) of \(r["stacks"]?.int ?? 0) UV stacks (raw and _conv)."
            } else if j.finished == "error" {
                tableStatus = "Failed: \(j.text)"
            }
        } catch { tableStatus = error.localizedDescription }
        if job === j { job = nil }
        await refresh(f)
        await loadGhosts()
    }

    func loadGhosts() async {
        guard let f = tableFolder,
              let t: JSONValue = try? await service.postJSON("api/uvir/ghost/table", ["folder": .string(f)], snake: false)
        else { ghosts = []; return }
        ghosts = t["stacks"]?.array.map { v in
            GhostRow(name: v["name"]?.string ?? "", path: v["path"]?.string ?? "", ok: v["ok"]?.bool ?? false,
                     amp: v["amp"]?.double ?? 0, dx: v["dx"]?.double ?? 0, dy: v["dy"]?.double ?? 0,
                     before: v["before"]?.double ?? 0, after: v["after"]?.double ?? 0, note: v["note"]?.string ?? "")
        }.filter { !$0.name.contains("_conv") } ?? []
        if ghostSelection == nil || !ghosts.contains(where: { $0.id == ghostSelection }) { ghostSelection = ghosts.first?.id }
        await loadGhostImage()
    }

    func loadGhostImage() async {
        guard let id = ghostSelection, let g = ghosts.first(where: { $0.id == id }) else { ghostImage = nil; return }
        if let data = try? await service.getData("api/uvir/ghost", ["path": g.path, "max": "720"]) {
            ghostImage = NSImage(data: data)
        }
    }

    func openTable(for path: String?) async {
        await refresh(path)
        stackFolder = tagged ? root : path
        rows = []
        tableStatus = tagged
            ? "Filters are set for this night. Find them again to check or change them."
            : "Find the filter of every stack from the IR ghost, then check and save."
        showFilters = true
        if tagged {
            await loadTable()
            await loadGhosts()
        }
    }

    // MARK: colour

    func compose(reference: String?) async -> [String] {
        guard let f = root ?? folder, !running else { return [] }
        let j = JobState(title: "Colour from UV + IR")
        job = j
        var params: [String: JSONValue] = [
            "folder": .string(f), "g_ir": .number(gIR), "lum_uv": .bool(brightnessUV),
            "colour_glow": .bool(!greyGlow), "source": .string(useProcessed ? "proc" : "derot")]
        if momentFromReference, let r = reference { params["ref"] = .string(r) }
        var out: [String] = []
        do {
            try await service.runJob("compose", params: params, into: j)
            if j.finished == "done", let r = j.raw {
                out = r["previews"]?.array.compactMap(\.string) ?? []
                colourOutputs = out
                let notes = r["notes"]?.array.compactMap(\.string) ?? []
                colourStatus = "\(out.count) pictures in \(URL(fileURLWithPath: r["folder"]?.string ?? "").lastPathComponent)/"
                    + (notes.isEmpty ? "" : " · " + notes.joined(separator: " · "))
            } else if j.finished == "error" {
                colourStatus = "Failed: \(j.text)"
            }
        } catch { colourStatus = error.localizedDescription }
        try? await Task.sleep(for: .seconds(1))
        if job === j { job = nil }
        await refresh(folder)
        return out
    }

    /// The derotated UV or IR images the colour is made from (Process them, then make the colour again).
    func derotatedFolder(_ flt: String) -> String? {
        guard let r = root else { return nil }
        return r + "/compose/" + flt
    }
}

// MARK: - views

/// UV / IR chip beside a stack.
struct FilterChip: View {
    let filter: String
    var body: some View {
        Text(filter)
            .font(Theme.brand(10, .semibold))
            .padding(.horizontal, 6).padding(.vertical, 1.5)
            .foregroundStyle(filter == "UV" ? Color(red: 0.55, green: 0.62, blue: 1.0) : Color(red: 1.0, green: 0.55, blue: 0.45))
            .background(Capsule().strokeBorder(.secondary.opacity(0.5), lineWidth: 0.8))
            .hint(filter == "UV" ? "Taken through the UV filter" : "Taken through the IR filter")
    }
}

/// The filter table: suggestion per stack, picker to change it, save -> split + ghost removal;
/// the cleaned UV stacks before / after on the right.
struct FiltersSheet: View {
    @Environment(UvirStore.self) private var store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        @Bindable var store = store
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Venus filters").font(Theme.brand(17, .semibold))
                    Text(store.tableFolder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if let j = store.job { ProgressView().controlSize(.small); Text(j.text).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
            }
            .padding(16)
            Divider()
            HSplitView {
                VStack(spacing: 8) {
                    Table($store.rows) {
                        TableColumn("Stack") { $r in Text(r.tag).font(.body.monospacedDigit()) }.width(70)
                        TableColumn("UT") { $r in Text(r.clock).font(.body.monospacedDigit()) }.width(70)
                        TableColumn("Ghost") { $r in
                            Text(r.score.map { $0.formatted(.number.precision(.fractionLength(3))) } ?? "–")
                                .font(.body.monospacedDigit()).foregroundStyle(.secondary)
                        }.width(54)
                        TableColumn("Filter") { $r in
                            Picker("", selection: $r.choice) {
                                Text("UV").tag("UV"); Text("IR").tag("IR"); Text("–").tag("-")
                            }
                            .labelsHidden().pickerStyle(.segmented).frame(width: 120)
                        }.width(130)
                        TableColumn("From") { $r in
                            Text(r.choice != (r.given ?? r.suggestion ?? "-") ? "changed" : r.given != nil ? "given" : r.suggestion != nil ? "suggested" : "unsure")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .overlay {
                        if store.rows.isEmpty {
                            ContentUnavailableView {
                                Label("No table yet", systemImage: "camera.filters")
                            } description: {
                                Text("Scores every stack's ghost and splits the night into UV and IR (about 2 s per stack).")
                            } actions: {
                                Button("Find filters") { Task { await store.suggest() } }
                                    .buttonStyle(.glassProminent).tint(Theme.astro).disabled(store.running)
                            }
                        }
                    }
                    Text(store.tableStatus).font(.caption).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }
                .padding(12)
                .frame(minWidth: 470)
                GhostPanel()
                    .frame(minWidth: 320)
            }
            Divider()
            HStack {
                Button("Find filters") { Task { await store.suggest() } }
                    .disabled(store.running || store.tableFolder == nil)
                    .hint("Suggest UV or IR for every stack from the IR ghost and the disc's shape")
                if store.tagged {
                    Button("Remove ghost again") { Task { await store.clean() } }
                        .disabled(store.running)
                        .hint("Clean the UV stacks again into filters/UV/deghost (the originals never change)")
                }
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Save & remove ghost") { Task { await store.saveAndClean() } }
                    .buttonStyle(.glassProminent).tint(Theme.astro)
                    .disabled(store.rows.isEmpty || store.running)
                    .hint("Write the table to derot.toml [filters], link the stacks into filters/UV and filters/IR, then remove the IR ghost from the UV stacks")
            }
            .padding(16)
        }
        .frame(minWidth: 860, minHeight: 560)
    }
}

/// A cleaned UV stack before and after (1x and 4x stretch) with its fitted ghost.
struct GhostPanel: View {
    @Environment(UvirStore.self) private var store

    var body: some View {
        @Bindable var store = store
        VStack(alignment: .leading, spacing: 8) {
            Text("Ghost removal").font(Theme.brand(13, .semibold))
            if store.ghosts.isEmpty {
                Text("After saving, each UV stack is shown here before and after its IR ghost is removed.")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
            } else {
                Picker("Stack", selection: $store.ghostSelection) {
                    ForEach(store.ghosts) { g in Text(g.name).tag(Optional(g.id)) }
                }
                .onChange(of: store.ghostSelection) { Task { await store.loadGhostImage() } }
                if let img = store.ghostImage {
                    Image(nsImage: img).resizable().interpolation(.none).aspectRatio(contentMode: .fit)
                        .clipShape(.rect(cornerRadius: 6))
                }
                if let g = store.ghosts.first(where: { $0.id == store.ghostSelection }) {
                    Text(g.ok
                         ? "Ghost \(Int((g.amp * 100).rounded())) % of the planet at (\(g.dx, specifier: "%+.1f"), \(g.dy, specifier: "%+.1f")) px; light beside the disc \(g.before, specifier: "%.3f") → \(g.after, specifier: "%.3f")"
                         : "Left as it was: \(g.note.isEmpty ? "no clear ghost" : g.note)")
                        .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
                Spacer(minLength: 0)
            }
        }
        .padding(12)
    }
}

/// Derotate tab: colour from the night's UV and IR stacks.
struct ColourSection: View {
    @Environment(DerotateStore.self) private var derot
    @Environment(AppModel.self) private var app

    var body: some View {
        let store = app.uvir
        @Bindable var s = store
        Section("Colour (UV + IR)") {
            if !store.tagged {
                Text("Venus stacks: tag each one UV or IR (suggested from the IR ghost) to make colour images and maps.")
                    .font(.caption).foregroundStyle(.secondary)
                Button { Task { await store.openTable(for: derot.folder) } } label: {
                    Label("Filters…", systemImage: "camera.filters").frame(maxWidth: .infinity)
                }
                .hint("Filters", "Check which stacks were taken through the UV and the IR filter.")
                .buttonStyle(.glass).tint(nil)
            } else {
                LabeledContent("IR in green") {
                    HStack {
                        SteppedSlider(value: $s.gIR, range: 0...1, step: 0.05).frame(width: 120)
                        Text("\(Int((s.gIR * 100).rounded())) %").font(.body.monospacedDigit()).frame(width: 40, alignment: .trailing)
                    }
                }
                .hint("G = this share of IR + the rest of UV (your Photoshop recipe: 50 %)")
                Toggle("Brightness from UV", isOn: $s.brightnessUV)
                    .hint("The cloud detail is in UV: each pixel keeps the mix's colour at UV's brightness")
                Toggle("Grey glow around the planet", isOn: $s.greyGlow)
                    .hint("IR's halo is wider than UV's and turns orange beyond the limb; this fades the colour to grey there")
                Toggle("Use processed UV and IR", isOn: $s.useProcessed)
                    .hint("Take the newest processed version (_proc) of each derotated UV / IR image when there is one")
                Toggle("At the reference time above", isOn: $s.momentFromReference)
                    .hint("Off: the middle of the time both filters were taken")
                Button { Task { await run() } } label: {
                    Label("Make colour image", systemImage: "paintpalette").frame(maxWidth: .infinity)
                }
                .buttonStyle(.glass).tint(nil)
                .disabled(store.running || derot.running)
                .hint("Derotate UV and IR to the same moment and frame (kept in compose/UV and compose/IR), then mix them into compose/")
                HStack {
                    Button("Process UV…") { process("UV") }
                    Button("Process IR…") { process("IR") }
                    Button("Filters…") { Task { await store.openTable(for: derot.folder) } }
                }
                .buttonStyle(.borderless)
                .hint("Open the derotated UV or IR images in the Process tab; save there, then make the colour image again")
                if !store.colour.isEmpty {
                    Picker("Show", selection: Binding(get: { derot.colourOnStage ?? "" }, set: { derot.showColour($0) })) {
                        ForEach(store.colour, id: \.self) { p in
                            Text(URL(fileURLWithPath: p).deletingPathExtension().lastPathComponent).tag(p)
                        }
                    }
                }
                Text(store.colourStatus).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
        }
    }

    private func run() async {
        let ref = derot.refLabel.range(of: #"\d{1,2}:\d{2}(:\d{2})?"#, options: .regularExpression).map { String(derot.refLabel[$0]) }
        let out = await app.uvir.compose(reference: ref)
        if let first = out.first(where: { $0.contains("_preview") }) ?? out.first { derot.showColour(first) }
    }

    private func process(_ flt: String) {
        guard let d = app.uvir.derotatedFolder(flt) else { return }
        derot.outcomeFolder = d
        derot.outcomeImage = nil
        derot.outcomeGen += 1
        app.select(.process)
    }
}
