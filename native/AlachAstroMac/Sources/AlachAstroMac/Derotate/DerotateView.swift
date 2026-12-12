import AppKit
import Charts
import SwiftUI

// MARK: - view

struct DerotateView: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showPanel = true
    @State private var showOptions = true

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            DerotateFrameList()
                .navigationSplitViewColumnWidth(min: 290, ideal: 310)
        } detail: {
            VStack(spacing: 0) {
                DerotateStage()
                if showPanel {
                    SessionPanel()
                        .frame(height: 250)
                }
            }
            .nightStep(.derotate) { p in Task { await store.open(p) } }
            .inspector(isPresented: $showOptions) {
                DerotateSidebar().inspectorColumnWidth(min: 320, ideal: 340, max: 460)
            }
        }
        .navigationTitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Derotate")
        .navigationSubtitle(store.folder == nil ? "Derotate" : "\(store.inUse) of \(store.frames.count) frames in use")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { app.openSession() } label: { Label("Open Session", systemImage: "folder") }
                    .help("Open a night's folder (⌘O)")
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Toggle(isOn: $store.showRaw) { Label("Show raw", systemImage: "square.on.square") }
                    .disabled(!store.hasBoth)
                    .help("Compare the preview (sharpened inputs) with the raw result")
                Toggle(isOn: $store.edges) { Label("RGB edges", systemImage: "camera.filters") }
                    .help("Each colour channel's edges in its own colour: white = aligned, fringes = shift")
                Toggle(isOn: $store.moons) { Label("Moons", systemImage: "moon.stars") }
                    .help("Brighten faint moons in the view; the planet is left as is")
                Toggle(isOn: $showPanel) { Label("Session analysis", systemImage: "chart.xyaxis.line") }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.run("preview") } } label: { Label("Preview", systemImage: "eye") }
                    .labelStyle(.titleAndIcon)
                    .help("Derotate with these options and show the result (⌘↩); Save image in the inspector writes it")
                    .buttonStyle(.glassProminent).tint(Theme.astro)
                    .disabled(store.frames.isEmpty || store.running)
                    .keyboardShortcut(.return, modifiers: .command)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showOptions.toggle() } label: { Label("Options", systemImage: "sidebar.trailing") }
            }
        }
        .task(id: store.folder) {
            await app.uvir.refreshIfNeeded(store.folder)
            store.uvirRoot = app.uvir.tagged ? app.uvir.root : nil
        }
        .task(id: app.session.rev) {
            if let f = app.session.take(.derotate), f != store.folder { await store.open(f) }
        }
        .task {
            // load the previous step's outcome: Measure's folder, again whenever it changed there
            if let f = app.measure.folder, app.measure.outcomeGen != store.handedGen {
                store.handedGen = app.measure.outcomeGen
                if f != store.folder {
                    let before = store.folder
                    await store.open(f)
                    if before != nil { app.session.notes[.derotate] = Handoff(text: "Opened Measure's stacks (\(URL(fileURLWithPath: f).lastPathComponent))", previous: before) }
                } else { await store.open(f) }
            }
        }
    }
}
