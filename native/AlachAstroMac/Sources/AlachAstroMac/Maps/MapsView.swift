import AppKit
import SwiftUI

/// Explore → Maps: the night's planet map, polar views, ring maps and the 3D globe (moved out of the
/// Derotate inspector, docs/design/ux-audit.md F4). It works on Derotate's store (same stacks, frame
/// selection and longitude system) but has its own stage, so a map never replaces Derotate's result.
struct MapsView: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    private func openInput(_ p: String) async {
        if isDirectory(p) { await app.openSession(p) } else { await store.openMap(p) }
    }

    var body: some View {
        NavigationSplitView {
            MapsList()
                .sidebarTop {
                    OpenControl(title: "Open night or map…", accept: DerotateStore.mapAccept, current: store.mapTif ?? store.folder,
                                hint: "A night's folder (its newest map shows), or one map .tif made by Make map. You can also drop it on this panel.") { p in
                        Task { await openInput(p) }
                    }
                }
                .openDrop(DerotateStore.mapAccept) { p in Task { await openInput(p) } }
                .sidebarColumn()
        } detail: {
            MapsStage()
                .viewBar(.maps)
                .inspector(isPresented: $showInspector) {
                    Form {
                        MapSection()
                    }
                    .formStyle(.grouped)
                    .inspectorColumn()
                }
        }
        .navigationTitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Maps")
        .navigationSubtitle(store.mapTif == nil ? "No map yet" : (DerotateStore.mapNames[store.mapOnStage ?? ""] ?? "Map"))
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.makeMap() } } label: { Label("Make map", systemImage: "globe.americas") }
                    .labelStyle(.titleAndIcon)   // plain: the inspector's Make map is the one accent (ux-audit-2 I5)
                    .disabled(store.frames.isEmpty || store.running || store.mapProj.isEmpty)
                    .hint("Every stack in use into <folder>/maps: map, polar views, coverage, log")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Inspector", systemImage: "sidebar.trailing") }
                    .hint("Map options  ⌥⌘I", "Show or hide the panel on the right.")
                    .keyboardShortcut("i", modifiers: [.command, .option])
            }
        }
        .task(id: app.session.rev) {
            // the session's stacks, when Derotate has not opened them yet
            if store.folder == nil, let f = app.session.folder(for: .derotate) { await store.open(f) }
            await store.loadExistingMap()
        }
        .task(id: store.folder) { await store.loadExistingMap() }
    }
}

/// What the night's map gave: each projection, the ring maps and the globe; selecting shows it.
struct MapsList: View {
    @Environment(DerotateStore.self) private var store

    private var items: [String] {
        ["cyl", "north", "south", "rings", "rings_plan"].filter { store.mapPreviews[$0] != nil }
            + (store.mapTif != nil ? ["globe"] : [])
    }

    var body: some View {
        List(selection: Binding(get: { store.mapOnStage }, set: { if let p = $0 { store.showMap(p) } })) {
            Section(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Maps") {
                ForEach(items, id: \.self) { p in
                    Label(DerotateStore.mapNames[p] ?? p, systemImage: symbol(p)).tag(p)
                }
            }
            if let c = store.mapCoverage, let img = NSImage(contentsOfFile: c) {
                Section("Longitudes each stack added") {
                    Image(nsImage: img).resizable().interpolation(.none).frame(height: 50)
                        .clipShape(.rect(cornerRadius: 4))
                        .accessibilityLabel("Longitude coverage of the map")
                }
            }
        }
        .overlay {
            if items.isEmpty {
                ContentUnavailableView {
                    Label("No map yet", systemImage: "globe.europe.africa")
                } description: {
                    Text(store.folder == nil ? "Open a night with measured stacks (⌘O)."
                         : "Make map unrolls every stack in use into one map of the planet.")
                } actions: {
                    if store.folder != nil {
                        Button("Make map") { Task { await store.makeMap() } }
                            .disabled(store.frames.isEmpty || store.running)
                    }
                }
            }
        }
    }

    private func symbol(_ p: String) -> String {
        switch p {
        case "cyl": "map"
        case "north", "south": "circle.circle"
        case "globe": "globe.europe.africa"
        default: "circle.dashed"
        }
    }
}

/// A map picture or the 3D globe, with the job and error banners.
struct MapsStage: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        Group {
            if store.mapOnStage == "globe" {
                GlobeStage(model: store.globe)
            } else {
                ImageStage(image: store.mapImage, pixelSize: store.mapImageSize, camera: store.mapCamera,
                           fitRect: CGRect(origin: .zero, size: store.mapImageSize)) { _ in EmptyView() }
                    .overlay(alignment: .topTrailing) {
                        ZoomControls(camera: store.mapCamera, fitRect: CGRect(origin: .zero, size: store.mapImageSize)).padding(14)
                    }
            }
        }
        .overlay(alignment: .bottom) {
            if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
        }
        .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
        .overlay(alignment: .topLeading) {
            if let p = store.mapOnStage {
                Text("\(store.uvirRoot != nil && store.hasMapKinds ? store.mapKind + " · " : "")\(DerotateStore.mapNames[p] ?? p)")
                    .font(Theme.brand(12, .medium))
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassEffect(.regular, in: .capsule)
                    .padding(14)
            }
        }
    }
}
