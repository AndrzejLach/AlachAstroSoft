import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct NightPreset: Decodable, Hashable, Sendable {
    let name: String; let description: String; let title: String?; let stack: Bool?
    var label: String { title ?? name }
}

/// One group's outcome of a night run (night.py's group-done entry).
struct NightResult: Identifiable, Sendable {
    let group: String
    let folder: String
    let measured: Int
    let flagged: Int
    let outputs: [String]
    let processed: [String]
    let leftOut: [String]
    let warnings: [String]
    var id: String { group + folder }

    init(_ v: JSONValue) {
        group = v["group"]?.string ?? ""
        folder = v["folder"]?.string ?? ""
        measured = v["measured"]?.int ?? 0
        flagged = v["flagged"]?.int ?? 0
        outputs = v["outputs"]?.array.compactMap(\.string) ?? []
        processed = v["processed"]?.array.compactMap(\.string) ?? []
        leftOut = v["left_out"]?.array.compactMap(\.string) ?? []
        warnings = v["warnings"]?.array.compactMap(\.string) ?? []
    }
}
struct NightPresets: Decodable, Sendable { let presets: [NightPreset]; let `default`: String }
struct NightGroup: Decodable, Identifiable, Hashable, Sendable {
    let planet: String; let frames: String; let spanMin: Double; let size: String
    let folder: String; let key: String; let night: String
    var id: String { night + "|" + key }
}
struct NightPlan: Decodable, Sendable {
    let groups: [NightGroup]; let notes: [String]; let description: String
    var captures: [NightCapture]? = nil   // what a preset that stacks starts from
}
struct NightCapture: Decodable, Identifiable, Hashable, Sendable {
    let path: String; let name: String; let stacked: Bool
    var id: String { path }
}

struct LogLine: Identifiable, Sendable {
    let id: Int
    let text: String
    let kind: String
}

@MainActor @Observable
final class NightStore {
    let service: DerotService
    var folders: [String] = []
    var presets: [NightPreset] = []
    var preset = "series-20m" { didSet { if preset != oldValue { Task { await rescan() } } } }
    var outputs = "raw,preview" { didSet { if outputs != oldValue { Task { await rescan() } } } }
    var groups: [NightGroup] = []
    var captures: [NightCapture] = []
    var notes: [String] = []
    var log: [LogLine] = []
    var job: JobState?
    var nights: [String] = []
    var summary: NSImage?
    var summaryPath: String?
    var error: String?
    /// Overview: also run Process Auto on each derotated picture.
    var postprocess = UserDefaults.standard.object(forKey: "nightPostprocess") as? Bool ?? true {
        didSet { UserDefaults.standard.set(postprocess, forKey: "nightPostprocess") }
    }
    var results: [NightResult] = []
    /// The session the Overview was last set up for (folders + preset follow it once).
    var sessionRev = -1

    init(service: DerotService) { self.service = service }

    var presetDescription: String { presets.first { $0.name == preset }?.description ?? "" }
    var presetTitle: String { presets.first { $0.name == preset }?.label ?? preset }

    /// The session became `root`: plan it with the preset that suits what it holds.
    func follow(_ root: String, kind: String) async {
        await loadPresets()
        folders = [root]
        results = []
        log = []
        summary = nil
        let want = kind == "captures" ? "stack-and-derotate" : "recommended"
        if presets.contains(where: { $0.name == want }), preset != want { preset = want }   // didSet rescans
        else { await rescan() }
    }
    var running: Bool { job?.running ?? false }

    func loadPresets() async {
        guard presets.isEmpty else { return }
        if let p: NightPresets = try? await service.getJSON("api/night/presets") {
            presets = p.presets
            if !presets.contains(where: { $0.name == preset }) { preset = p.default }
        }
    }

    func add(_ path: String) {
        guard !folders.contains(path) else { return }
        folders.append(path)
        Task { await rescan() }
    }

    func clear() { folders = []; groups = []; captures = []; notes = []; Task { await rescan() } }

    private var outputList: [JSONValue] { outputs.split(separator: ",").map { .string(String($0)) } }

    func rescan() async {
        guard !folders.isEmpty else { groups = []; captures = []; notes = []; return }
        do {
            let p: NightPlan = try await service.postJSON("api/night/plan", [
                "folders": .array(folders.map { .string($0) }), "preset": .string(preset),
                "outputs": .array(outputList)])
            groups = p.groups
            captures = p.captures ?? []
            notes = p.notes
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func append(_ text: String, _ kind: String) {
        log.append(LogLine(id: log.count, text: text, kind: kind))
    }

    /// The preset stacks captures first and there are some: the groups follow from them.
    var stacks: Bool { !captures.isEmpty }

    func canRun(ticked: [String]) -> Bool { stacks ? !ticked.isEmpty : !groups.isEmpty }

    /// `ticked`: the captures a stacking preset works on (nil = all).
    func run(dryRun: Bool = false, ticked: [String]? = nil) async {
        guard !folders.isEmpty, !running else { return }
        let picked = ticked ?? captures.map(\.path)
        log = []
        nights = []
        let j = JobState(title: dryRun ? "Plan (dry run)" : stacks ? "Processing \(picked.count) capture\(picked.count == 1 ? "" : "s") · \(preset)" : "Processing \(groups.count) groups · \(preset)")
        job = j
        for n in notes { append("note: \(n)", "note") }
        results = []
        var params: [String: JSONValue] = [
            "folders": .array(folders.map { .string($0) }), "preset": .string(preset),
            "outputs": .array(outputList), "dry_run": .bool(dryRun)]
        if stacks { params["captures"] = .array(picked.map { .string($0) }) }
        if postprocess && !dryRun { params["postprocess"] = .string("auto") }
        do {
            try await service.runJob("night", params: params, into: j) { [weak self] ev in
                guard let self, ev.kind == "progress", let t = ev.text, !t.hasPrefix("note: ") || ev.raw?["event"] != nil else { return }
                let k = ev.raw?["event"]?["kind"]?.string ?? "progress"
                // as the Qt log: plan/done are not logged, a step only labels the progress
                if ["plan", "step", "done"].contains(k) { return }
                if k == "note" && self.notes.contains(where: { "note: \($0)" == t }) { return }
                self.append(t, k)
            }
            let r = j.raw
            nights = r?["nights"]?.array.compactMap(\.string) ?? []
            results = r?["results"]?.array.map(NightResult.init) ?? []
            if j.finished == "done" {
                if dryRun {
                    if stacks { for c in picked { append("would stack \(URL(fileURLWithPath: c).lastPathComponent)", "plan") } }
                    else { for g in groups { append("would process \(g.folder) · \(g.planet) · \(g.frames) frames · \(String(format: "%.1f", g.spanMin)) min", "plan") } }
                    j.text = stacks ? "Dry run: \(picked.count) captures, nothing written" : "Dry run: \(groups.count) groups, nothing written"
                } else {
                    j.text = stacks ? "Done (\(r?["groups_done"]?.int ?? 0) groups)" : "Done (\(r?["groups_done"]?.int ?? 0)/\(groups.count) groups)"
                }
                if let s = r?["summary"]?.string {
                    summaryPath = s
                    summary = NSImage(data: (try? await service.getData("api/image", ["path": s])) ?? Data())
                }
            } else if j.finished == "cancelled" {
                j.text = "Cancelled"
            } else if j.finished == "error" {
                append("ERROR: \(j.text)", "error")
            }
            if stacks, !dryRun { await rescan() }   // the new stacks are groups now
        } catch { self.error = error.localizedDescription; job = nil }
    }

    func cancel() {
        guard let j = job, j.running, !j.id.isEmpty else { return }
        Task { try? await service.cancelJob(j.id) }
    }

    func reveal() {
        guard let n = nights.last else { return }
        let dir = URL(fileURLWithPath: n).appendingPathComponent("derot-night")
        NSWorkspace.shared.activateFileViewerSelecting([FileManager.default.fileExists(atPath: dir.path) ? dir : URL(fileURLWithPath: n)])
    }
}

/// Night → Overview: the guided front door (docs/design/ux-audit.md, phase 3). Drop or open a
/// night; it says what it found and what it will do; one button runs the whole night; then it
/// lists what needs a look, each with a link to the step that fixes it. The preset, outputs,
/// several folders and the log are under Advanced.
struct NightView: View {
    @Environment(NightStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var dropping = false
    @State private var showInspector = false
    @AppStorage("overviewAdvanced") private var advanced = false
    @State private var savePreset = false
    /// No night open: the drop zone has the open button and recent nights, so no left panel (owner).
    @State private var columns: NavigationSplitViewVisibility = .detailOnly

    private var ticked: [String] { app.session.ticked(store.captures.map(\.path)) }
    private var empty: Bool { app.session.root == nil && store.folders.isEmpty }

    var body: some View {
        @Bindable var store = store
        NavigationSplitView(columnVisibility: $columns) {
            SessionSidebar().sidebarColumn()
                .toolbar(removing: empty ? .sidebarToggle : nil)
        } detail: {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if empty {
                    dropZone
                } else {
                    foundCard
                    if app.session.status?.kind != nil, app.session.status?.kind != "empty" { stepsCard }
                    if !store.results.isEmpty || store.summary != nil { reviewCard }
                    advancedCard
                }
            }
            .padding(24)
            .frame(maxWidth: 900, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .viewBar(.night)
        .overlay(alignment: .bottom) {
            if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
        }
        .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
        .overlay { if dropping { RoundedRectangle(cornerRadius: 16).strokeBorder(Theme.astro, lineWidth: 3).padding(8).allowsHitTesting(false) } }
        .dropDestination(for: URL.self) { urls, _ in
            guard let d = urls.first(where: { (try? $0.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true || isCapture($0) }) else { return false }
            Task { await app.session.open(d.path) }
            return true
        } isTargeted: { dropping = $0 }
        .inspector(isPresented: $showInspector) {
            Group {
                if let img = store.summary {
                    ScrollView { Image(nsImage: img).resizable().scaledToFit().padding(8).accessibilityLabel("Night summary contact sheet") }
                } else {
                    ContentUnavailableView("Night summary", systemImage: "photo.on.rectangle",
                                           description: Text("The night's derotated images appear here."))
                }
            }
            .inspectorColumn()
        }
        }
        .navigationTitle(app.session.name ?? "Night")
        .navigationSubtitle(store.groups.isEmpty ? "Session" : "Session · \(store.groups.count) group\(store.groups.count == 1 ? "" : "s") · \(store.presetTitle)")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItem(placement: .primaryAction) {
                Button { store.reveal() } label: { Label("Reveal in Finder", systemImage: "folder") }
                    .hint("Reveal in Finder", "Show the night's folder in Finder.")
                    .disabled(store.nights.isEmpty)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                if store.running {
                    Button(role: .cancel) { store.cancel() } label: { Label("Cancel", systemImage: "stop.fill") }
                        .hint("Cancel", "Stop the running job; what is finished stays.")
                } else {
                    Button { Task { await store.run(ticked: ticked) } } label: { Label("Process night", systemImage: "play.fill") }
                        .labelStyle(.titleAndIcon)   // plain: the card's button is the one accent (ux-audit-2)
                        .disabled(!store.canRun(ticked: ticked))
                        .keyboardShortcut(.return, modifiers: .command)
                        .hint("Run the whole night as described (⌘↩)")
                }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Summary", systemImage: "sidebar.trailing") }
                    .hint("Summary", "Show or hide the panel on the right.")
            }
        }
        .onChange(of: empty, initial: true) { _, e in
            withAnimation(e ? nil : .default) { columns = e ? .detailOnly : .all }
        }
        .task { await store.loadPresets() }
        .task(id: app.session.rev) {
            guard store.sessionRev != app.session.rev, let r = app.session.root else { return }
            store.sessionRev = app.session.rev
            await store.follow(r, kind: app.session.status?.kind ?? "stacks")
        }
    }

    // MARK: no night yet

    private var dropZone: some View {
        VStack(spacing: 16) {
            Image(systemName: "moon.stars").font(.system(size: 44)).foregroundStyle(.secondary)
                .accessibilityHidden(true)
            Text("Drop a night's folder here").font(Theme.brand(24, .semibold))
            Text("Captures (SER / AVI) or stacks (TIFF / PNG). AlachAstroSoft finds what is there, says what it will do, and runs the whole night with one click.")
                .multilineTextAlignment(.center).foregroundStyle(.secondary).frame(maxWidth: 520)
            Button("Open Session…") { app.openSession() }
                .buttonStyle(.glassProminent).alachTint().controlSize(.large)
            if !app.session.recent.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Recent").font(.headline)
                    ForEach(app.session.recent.prefix(5), id: \.self) { r in
                        Button { Task { await app.session.open(r) } } label: {
                            Label(URL(fileURLWithPath: r).lastPathComponent, systemImage: "clock.arrow.circlepath")
                        }
                        .buttonStyle(.borderless)
                        .hint(r)
                    }
                }
                .padding(.top, 8)
            }
        }
        .frame(maxWidth: .infinity, minHeight: 380)
        .padding(30)
        .background(RoundedRectangle(cornerRadius: 18).strokeBorder(style: StrokeStyle(lineWidth: 1.5, dash: [7, 5])).foregroundStyle(.secondary.opacity(0.5)))
    }

    // MARK: what was found + what will happen

    private var foundCard: some View {
        @Bindable var store = store
        let st = app.session.status
        return GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                if let st {
                    Text(foundText(st)).font(.body)
                }
                if store.captures.count > 1 {
                    CaptureTickBar(paths: store.captures.map(\.path))
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 300), alignment: .leading)], alignment: .leading, spacing: 6) {
                        ForEach(store.captures) { c in
                            HStack(spacing: 6) {
                                CaptureTick(path: c.path, name: c.name).lineLimit(1).truncationMode(.middle)
                                if c.stacked { Text("stacked").font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                    }
                }
                if store.groups.isEmpty {
                    Text(store.folders.isEmpty ? "No folder." : (st?.kind == "captures"
                        ? "The captures are stacked first; the groups appear once there are stacks."
                        : "No stack groups to process with “\(store.presetTitle)”."))
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(store.groups) { g in
                        HStack(spacing: 10) {
                            Image(systemName: "circle.fill").font(.system(size: 7)).foregroundStyle(.secondary).accessibilityHidden(true)
                            Text("\(g.planet) · \(g.frames) stacks over \(String(format: "%.0f", g.spanMin)) min · \(g.size) px")
                            Spacer()
                            Text(g.folder).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
                Divider()
                VStack(alignment: .leading, spacing: 4) {
                    Text("Will do: \(store.presetTitle)").font(.headline)
                    Text(store.presetDescription).font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Toggle("Also sharpen and colour each result (Process: Auto)", isOn: $store.postprocess)
                    .hint("Writes a _proc version of every derotated picture with the Auto recipe; the derotated originals stay")
                HStack {
                    Button { Task { await store.run(ticked: ticked) } } label: {
                        Label("Process night", systemImage: "play.fill").padding(.horizontal, 6)
                    }
                    .hint("Process night  ⌘↩", "Run everything the plan above lists for this night, one step after another.")
                    .buttonStyle(.glassProminent).alachTint().controlSize(.large)
                    .disabled(!store.canRun(ticked: ticked) || store.running)
                    Button("Change…") { advanced = true }
                        .buttonStyle(.borderless)
                        .hint("Choose another preset, outputs or more folders (Advanced below)")
                }
                ForEach(store.notes, id: \.self) { n in
                    Label(n, systemImage: "info.circle").font(.caption).foregroundStyle(.secondary)
                }
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: {
            Label(app.session.name ?? "Night", systemImage: "moon.stars").font(Theme.brand(15, .semibold))
        }
    }

    // MARK: where the night stands (ux-audit-2 O1)

    /// Each step with its state and a way to open it: the page used to be one card in an empty window.
    private var stepsCard: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(AppArea.process.tabs.filter { $0 != .night }) { t in
                    let st = app.session.status?.step(t)
                    HStack(spacing: 10) {
                        Image(systemName: Self.icon(st?.state)).foregroundStyle(Self.tint(st?.state)).frame(width: 18)
                            .accessibilityHidden(true)
                        Text(t.title).font(.body.weight(.medium)).frame(width: 80, alignment: .leading)
                        Text(st?.text ?? "—").foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Button("Open") { app.select(t) }.controlSize(.small)
                            .hint("Open \(t.title)\(t.digit.map { " (⌘\($0))" } ?? "")")
                    }
                    .accessibilityElement(children: .combine)
                    if t != .process { Divider() }
                }
                if let img = store.summary {
                    Image(nsImage: img).resizable().scaledToFit().frame(maxHeight: 260)
                        .clipShape(.rect(cornerRadius: 8)).padding(.top, 6)
                        .accessibilityLabel("Night summary contact sheet")
                }
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: {
            Label("Where this night stands", systemImage: "list.bullet").font(Theme.brand(15, .semibold))
        }
    }

    static func icon(_ state: String?) -> String {
        switch state { case "done": "checkmark.circle.fill"; case "review": "exclamationmark.circle.fill"; case "stale": "arrow.clockwise.circle"; default: "circle" }
    }

    static func tint(_ state: String?) -> Color {
        switch state { case "done": Theme.ink; case "review", "stale": Theme.run; default: .secondary }
    }

    private func foundText(_ st: SessionStatus) -> String {
        switch st.kind {
        case "captures": "Found \(st.steps["capture"]?.count ?? 0) captures (SER / AVI). " + (st.steps["stack"]?.state == "done" ? "Already stacked: \(st.steps["stack"]?.text ?? "")." : "Not stacked yet.")
        case "stacks": "Found stacks: \(st.steps["measure"]?.text ?? "")."
        default: "Nothing to process was found in this folder."
        }
    }

    // MARK: review

    private var reviewCard: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                ForEach(store.results) { r in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(r.group).font(.headline)
                        Text("\(r.measured) measured · \(r.outputs.count) derotated" + (r.processed.isEmpty ? "" : " · \(r.processed.count) processed"))
                            .foregroundStyle(.secondary)
                        if r.flagged > 0 {
                            fixRow("\(r.flagged) stack\(r.flagged == 1 ? "" : "s") need a look (outline fit)", "Review in Measure", tint: Theme.run) {
                                app.measure.filter = "review"
                                app.select(.measure)
                            }
                        }
                        if !r.leftOut.isEmpty {
                            fixRow("\(r.leftOut.count) left out: \(r.leftOut.prefix(2).joined(separator: "; "))\(r.leftOut.count > 2 ? "…" : "")", "Change in Derotate") {
                                app.select(.derotate)
                            }
                        }
                        ForEach(r.warnings, id: \.self) { w in
                            Label(w, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(Theme.run)
                        }
                        if let out = (r.processed.first ?? r.outputs.first) {
                            HStack {
                                Button("Open in Process") {
                                    Task { await app.process.openFolder(URL(fileURLWithPath: out).deletingLastPathComponent().path, select: out) }
                                    app.select(.process)
                                }
                                Button("Make a map") { app.select(.maps) }
                                Button("Reveal") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: out)]) }
                            }
                            .controlSize(.small)
                        }
                    }
                    Divider()
                }
                if store.results.isEmpty, store.summary != nil {
                    Text("Done. The night's pictures are in the summary (sidebar).").foregroundStyle(.secondary)
                }
                if store.summary != nil {
                    Button("Show summary") { showInspector = true }.controlSize(.small)
                }
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: {
            Label("Results", systemImage: "checkmark.seal").font(Theme.brand(15, .semibold))
        }
    }

    private func fixRow(_ text: String, _ action: String, tint: Color = .secondary, _ go: @escaping () -> Void) -> some View {
        HStack {
            Label(text, systemImage: "exclamationmark.circle").foregroundStyle(tint).lineLimit(2)
            Spacer()
            Button(action, action: go).controlSize(.small)
        }
    }

    // MARK: advanced

    private var advancedCard: some View {
        @Bindable var store = store
        return DisclosureGroup("Advanced: preset, outputs, folders, log", isExpanded: $advanced) {
            VStack(alignment: .leading, spacing: 12) {
                Picker("Preset", selection: $store.preset) {
                    ForEach(store.presets, id: \.name) { p in Text(p.label).tag(p.name).help(p.description) }
                }
                .hint("What the run does (command line: derot night --preset \(store.preset))")
                Picker("Outputs", selection: $store.outputs) {
                    Text("Raw + preview").tag("raw,preview")
                    Text("Raw only (main)").tag("raw")
                    Text("Preview only (_conv)").tag("preview")
                }
                .hint("Raw: derotated unsharpened stacks. Preview: the same derotation of the sharpened _conv stacks.")
                VStack(alignment: .leading, spacing: 4) {
                    Text("Folders").font(.headline)
                    ForEach(store.folders, id: \.self) { f in
                        HStack {
                            Label(URL(fileURLWithPath: f).lastPathComponent, systemImage: "folder").hint(f)
                            Spacer()
                            if store.folders.count > 1 {
                                Button("Remove") { store.folders.removeAll { $0 == f }; Task { await store.rescan() } }
                                    .buttonStyle(.borderless)
                            }
                        }
                    }
                    Button { if let f = chooseFolder(prompt: "Add") { store.add(f) } } label: {
                        Label("Add another night folder…", systemImage: "plus")
                    }
                    .hint("Add a folder", "Process another night's folder in the same run.")
                    .buttonStyle(.borderless)
                }
                HStack {
                    Button { Task { await store.run(dryRun: true, ticked: ticked) } } label: { Label("Dry run", systemImage: "list.bullet.clipboard") }
                        .disabled(!store.canRun(ticked: ticked) || store.running)
                        .hint("Show what would be done, write nothing")
                    Button { savePreset = true } label: { Label("Save as preset…", systemImage: "square.and.arrow.down") }
                        .hint("This preset with these outputs under a name of your own")
                        .sheet(isPresented: $savePreset) {
                            SavePresetSheet(service: store.service, base: store.preset, outputs: store.outputs) { name in
                                savePreset = false
                                if let name { Task { store.presets = []; await store.loadPresets(); store.preset = name } }
                            }
                        }
                }
                if !store.log.isEmpty {
                    Text("Log").font(.headline)
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(store.log) { l in
                            Text(l.text)
                                .font(.callout.monospaced())
                                .foregroundStyle(l.kind == "error" ? Theme.err : l.kind == "group-done" ? Theme.ink : l.kind == "note" ? .secondary : .primary)
                                .textSelection(.enabled)
                        }
                    }
                }
            }
            .padding(.top, 8)
        }
    }
}

/// Session's left panel: open a night (folder, one SER/AVI, or an image: its folder), what is open,
/// and the recent nights.
struct SessionSidebar: View {
    @Environment(AppModel.self) private var app
    static let accept = OpenAccept(folders: true, types: OpenAccept.captures + OpenAccept.images)

    private func open(_ p: String) {
        let ext = URL(fileURLWithPath: p).pathExtension.lowercased()
        let path = isDirectory(p) || OpenAccept.captures.contains(ext) ? p : URL(fileURLWithPath: p).deletingLastPathComponent().path
        Task { await app.openSession(path) }
    }

    var body: some View {
        List {
            if let s = app.session.status {
                Section("Night") {
                    Label(s.name, systemImage: "moon.stars").lineLimit(1).hint(s.root)
                    Text(s.kind == "captures" ? "Captures (SER / AVI)" : s.kind == "stacks" ? "Stacks" : "Nothing to work on found")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            if !app.session.recent.isEmpty {
                Section("Recent") {
                    ForEach(app.session.recent.prefix(8), id: \.self) { r in
                        Button { Task { await app.session.open(r) } } label: {
                            Label(URL(fileURLWithPath: r).lastPathComponent, systemImage: "clock.arrow.circlepath").lineLimit(1)
                        }
                        .buttonStyle(.plain)
                        .hint(r)
                    }
                }
            }
        }
        .sidebarTop {
            OpenControl(title: "Open night…", accept: Self.accept, current: app.session.root,
                        hint: "A night's folder, one SER/AVI capture, or an image (its folder opens). ⌘O. You can also drop it on this panel.") { open($0) }
        }
        .openDrop(Self.accept) { open($0) }
    }
}
