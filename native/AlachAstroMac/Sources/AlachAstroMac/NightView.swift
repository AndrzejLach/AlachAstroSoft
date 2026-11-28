import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct NightPreset: Decodable, Hashable, Sendable { let name: String; let description: String }
struct NightPresets: Decodable, Sendable { let presets: [NightPreset]; let `default`: String }
struct NightGroup: Decodable, Identifiable, Hashable, Sendable {
    let planet: String; let frames: String; let spanMin: Double; let size: String
    let folder: String; let key: String; let night: String
    var id: String { night + "|" + key }
}
struct NightPlan: Decodable, Sendable { let groups: [NightGroup]; let notes: [String]; let description: String }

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
    var notes: [String] = []
    var log: [LogLine] = []
    var job: JobState?
    var nights: [String] = []
    var summary: NSImage?
    var summaryPath: String?
    var error: String?

    init(service: DerotService) { self.service = service }

    var presetDescription: String { presets.first { $0.name == preset }?.description ?? "" }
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

    func clear() { folders = []; groups = []; notes = []; Task { await rescan() } }

    private var outputList: [JSONValue] { outputs.split(separator: ",").map { .string(String($0)) } }

    func rescan() async {
        guard !folders.isEmpty else { groups = []; notes = []; return }
        do {
            let p: NightPlan = try await service.postJSON("api/night/plan", [
                "folders": .array(folders.map { .string($0) }), "preset": .string(preset),
                "outputs": .array(outputList)])
            groups = p.groups
            notes = p.notes
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func append(_ text: String, _ kind: String) {
        log.append(LogLine(id: log.count, text: text, kind: kind))
    }

    func run(dryRun: Bool = false) async {
        guard !folders.isEmpty, !running else { return }
        log = []
        nights = []
        let j = JobState(title: dryRun ? "Plan (dry run)" : "Processing \(groups.count) groups · \(preset)")
        job = j
        for n in notes { append("note: \(n)", "note") }
        do {
            try await service.runJob("night", params: [
                "folders": .array(folders.map { .string($0) }), "preset": .string(preset),
                "outputs": .array(outputList), "dry_run": .bool(dryRun)], into: j) { [weak self] ev in
                guard let self, ev.kind == "progress", let t = ev.text, !t.hasPrefix("note: ") || ev.raw?["event"] != nil else { return }
                let k = ev.raw?["event"]?["kind"]?.string ?? "progress"
                // as the Qt log: plan/done are not logged, a step only labels the progress
                if ["plan", "step", "done"].contains(k) { return }
                if k == "note" && self.notes.contains(where: { "note: \($0)" == t }) { return }
                self.append(t, k)
            }
            let r = j.raw
            nights = r?["nights"]?.array.compactMap(\.string) ?? []
            if j.finished == "done" {
                if dryRun {
                    for g in groups { append("would process \(g.folder) · \(g.planet) · \(g.frames) frames · \(String(format: "%.1f", g.spanMin)) min", "plan") }
                    j.text = "Dry run: \(groups.count) groups, nothing written"
                } else {
                    j.text = "Done (\(r?["groups_done"]?.int ?? 0)/\(groups.count) groups)"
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

struct NightView: View {
    @Environment(NightStore.self) private var store
    @State private var dropping = false
    @State private var showInspector = true

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            List {
                Section("Night folders") {
                    ForEach(store.folders, id: \.self) { f in
                        Label(URL(fileURLWithPath: f).lastPathComponent, systemImage: "folder")
                            .help(f)
                            .contextMenu { Button("Remove") { store.folders.removeAll { $0 == f }; Task { await store.rescan() } } }
                    }
                    Button { if let f = chooseFolder(prompt: "Add") { store.add(f) } } label: {
                        Label("Add night folder…", systemImage: "plus")
                    }
                    .buttonStyle(.borderless)
                }
                Section("Preset") {
                    Picker("Preset", selection: $store.preset) {
                        ForEach(store.presets, id: \.name) { p in Text(p.name).tag(p.name).help(p.description) }
                    }
                    .labelsHidden()
                    Text(store.presetDescription).font(.caption).foregroundStyle(.secondary)
                    Picker("Outputs", selection: $store.outputs) {
                        Text("Raw + preview").tag("raw,preview")
                        Text("Raw only (main)").tag("raw")
                        Text("Preview only (_conv)").tag("preview")
                    }
                    .help("Raw: derotated unsharpened stacks. Preview: the same derotation of the sharpened _conv stacks.")
                }
                Section {
                    Text("Drop night folders here. Stacks are found in sub-folders; processed/, animation/, derotated/ and WinJUPOS outputs are skipped.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .navigationSplitViewColumnWidth(min: 250, ideal: 290)
            .overlay { if dropping { RoundedRectangle(cornerRadius: 12).strokeBorder(Theme.astro, lineWidth: 2).padding(6) } }
            .dropDestination(for: URL.self) { urls, _ in
                let dirs = urls.filter { (try? $0.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true }
                for u in dirs { store.add(u.path) }
                return !dirs.isEmpty
            } isTargeted: { dropping = $0 }
        } detail: {
            VStack(spacing: 0) {
                Table(store.groups) {
                    TableColumn("Planet", value: \.planet).width(70)
                    TableColumn("Frames", value: \.frames).width(min: 60, ideal: 120)
                    TableColumn("Span (min)") { g in Text(String(format: "%.1f", g.spanMin)).monospacedDigit() }.width(80)
                    TableColumn("Size", value: \.size).width(90)
                    TableColumn("Folder", value: \.folder)
                }
                .frame(minHeight: 140, idealHeight: 220)
                .overlay {
                    if store.groups.isEmpty {
                        ContentUnavailableView("No stack groups", systemImage: "moon.stars",
                                               description: Text(store.folders.isEmpty ? "Add or drop a night folder." : "Nothing to process with this preset."))
                    }
                }
                Divider()
                ScrollViewReader { proxy in
                    List {
                        ForEach(store.notes.isEmpty || !store.log.isEmpty ? [] : store.notes.indices.map { $0 }, id: \.self) { i in
                            Text("note: \(store.notes[i])").font(.callout.monospaced()).foregroundStyle(.secondary)
                        }
                        ForEach(store.log) { l in
                            Text(l.text)
                                .font(.callout.monospaced())
                                .foregroundStyle(l.kind == "error" ? Theme.run : l.kind == "group-done" ? Theme.astro : l.kind == "note" ? .secondary : .primary)
                                .id(l.id)
                        }
                    }
                    .onChange(of: store.log.count) { _, n in if n > 0 { proxy.scrollTo(n - 1, anchor: .bottom) } }
                }
                .frame(minHeight: 160)
            }
            .overlay(alignment: .bottom) {
                if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
            }
            .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
            .inspector(isPresented: $showInspector) {
                Group {
                    if let img = store.summary {
                        ScrollView { Image(nsImage: img).resizable().scaledToFit().padding(8) }
                    } else {
                        ContentUnavailableView("Night summary", systemImage: "photo.on.rectangle",
                                               description: Text("The night's derotated images appear here."))
                    }
                }
                .inspectorColumnWidth(min: 260, ideal: 360, max: 700)
            }
        }
        .navigationTitle("Night")
        .navigationSubtitle("\(store.folders.count) folders · \(store.groups.count) groups · \(store.preset)")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { if let f = chooseFolder(prompt: "Add") { store.add(f) } } label: { Label("Add folder", systemImage: "folder.badge.plus") }
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Button { store.clear() } label: { Label("Clear", systemImage: "xmark.bin") }
                    .disabled(store.folders.isEmpty || store.running)
                Button { Task { await store.run(dryRun: true) } } label: { Label("Dry run", systemImage: "list.bullet.clipboard") }
                    .disabled(store.groups.isEmpty || store.running)
                    .help("Show what would be done, write nothing")
                Button { store.reveal() } label: { Label("Reveal in Finder", systemImage: "folder") }
                    .disabled(store.nights.isEmpty)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                if store.running {
                    Button(role: .cancel) { store.cancel() } label: { Label("Cancel", systemImage: "stop.fill") }
                } else {
                    Button { Task { await store.run() } } label: { Label("Process", systemImage: "play.fill") }
                        .buttonStyle(.glassProminent).tint(Theme.astro)
                        .disabled(store.groups.isEmpty)
                        .keyboardShortcut(.return, modifiers: .command)
                }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Summary", systemImage: "sidebar.trailing") }
            }
        }
        .task { await store.loadPresets() }
    }
}
