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
                .sidebarTop {
                    OpenControl(title: "Open stacks…", accept: OpenAccept(folders: true), current: store.folder,
                                hint: "A folder of measured stacks (the night): derotation combines several, so it opens folders only. You can also drop it on this panel.") { p in
                        Task { await app.openSession(p) }
                    }
                }
                .openDrop(OpenAccept(folders: true)) { p in Task { await app.openSession(p) } }
                .sidebarColumn()
        } detail: {
            VStack(spacing: 0) {
                DerotateStage()
                if showPanel {
                    SessionPanel()
                        .frame(height: 250)
                }
            }
            .viewBar(.derotate) { p in Task { await store.open(p) } }
            .inspector(isPresented: $showOptions) {
                DerotateSidebar().inspectorColumn()
            }
        }
        .navigationTitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Derotate")
        .navigationSubtitle(store.folder == nil ? "Derotate" : "\(store.inUse) of \(store.frames.count) frames in use")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Toggle(isOn: $store.showRaw) { Label("Show raw", systemImage: "square.on.square") }
                    .disabled(!store.hasBoth)
                    .hint("Compare the preview (sharpened inputs) with the raw result")
                Toggle(isOn: $store.edges) { Label("RGB edges", systemImage: "camera.filters") }
                    .hint("Each colour channel's edges in its own colour: white = aligned, fringes = shift")
                Toggle(isOn: $store.moons) { Label("Moons", systemImage: "moon.stars") }
                    .hint("Brighten faint moons in the view; the planet is left as is")
                Toggle(isOn: $showPanel) { Label("Session analysis", systemImage: "chart.xyaxis.line") }
                    .hint("Session analysis", "Score of every stack over the night, the recommended window and the reference time.")
            }
            // Preview (⌘↩) and Save image live in the inspector's Reference section: the toolbar overflowed
            // at 1320 px and hid this one (ux-audit-2 I1).
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showOptions.toggle() } label: { Label("Options", systemImage: "sidebar.trailing") }
                    .hint("Options", "Show or hide the panel on the right.")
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
