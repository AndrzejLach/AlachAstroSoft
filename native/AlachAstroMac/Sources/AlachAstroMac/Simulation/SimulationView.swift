import AppKit
import SwiftUI

// MARK: - view

struct SimulationView: View {
    @Environment(SimulationStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    var body: some View {
        NavigationSplitView {
            SimFileList()
            .sidebarTop {
                @Bindable var store = store
                Picker("Compare", selection: $store.mode) {
                    Label("Side by side", systemImage: "square.split.2x1").tag("side")
                    Label("Blink", systemImage: "eye").tag("blink")
                    Label("Swipe", systemImage: "rectangle.split.2x1.slash").tag("swipe")
                    Label("Overlay", systemImage: "circle.dashed.rectangle").tag("overlay")
                }
                .pickerStyle(.segmented)
                .labelStyle(.iconOnly)
                .labelsHidden()
                .disabled(store.moment != nil)
                .hint("Compare", store.moment != nil ? "A moment has no image to compare with: open a measured image to compare" : "Side by side · Blink (hold Space for the simulation) · Swipe (drag the divider, ← →) · Overlay (outlines on the image)")
                OpenControl(title: "Open images…", accept: SimulationStore.accept, current: store.folder,
                            hint: "A folder of measured images, or one measured image. You can also drop it on this panel.") { p in
                    Task { await store.openInput(p) }
                }
            }
            .openDrop(SimulationStore.accept) { p in Task { await store.openInput(p) } }
            .sidebarColumn()
        } detail: {
            SimStage()
                .viewBar(.simulation) { prev in
                    // Undo a hand-off from Ephemeris: back to the image shown before
                    Task { await store.openFolder(URL(fileURLWithPath: prev).deletingLastPathComponent().path, select: prev) }
                }
                .inspector(isPresented: $showInspector) {
                    SimInspector().inspectorColumn()
                }
        }
        .sheet(isPresented: Binding(get: { store.showSaveSheet }, set: { store.showSaveSheet = $0 })) { SavePicturesSheet() }
        .navigationTitle(store.moment.map { "\($0.planet.capitalized) at a moment" }
                         ?? store.path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Simulation")
        .navigationSubtitle(store.sources?.time.map { String($0.prefix(19)).replacingOccurrences(of: "T", with: " ") + " UT" } ?? "")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                @Bindable var store = store
                if store.mode == "side" && store.moment == nil {
                    Button { store.swapped.toggle() } label: { Label("Swap", systemImage: "arrow.left.arrow.right") }
                        .hint("Put the simulation on the left")
                }
                Toggle(isOn: $store.showOutlines) { Label("Outlines", systemImage: "circle.dashed") }
                    .hint("Draw the simulated limb, terminator, grid, longitude 0, rings and moons (Options → Compare: which pictures and lines)")
                Button { store.showSaveSheet = true } label: { Label("Save pictures…", systemImage: "square.and.arrow.down") }
                    .disabled(store.shown == nil || store.saving || store.moment != nil)
                    .hint("Write the simulation and the comparison pictures into the folder's simulated/ (like derot simulate)")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Options", systemImage: "sidebar.trailing") }
                    .hint("Options", "Show or hide the panel on the right.")
            }
        }
        // runs when the tab is shown and again when an earlier step's outcome changes meanwhile
        .task(id: "\(app.process.savedGen)/\(app.derotate.outcomeGen)/\(app.measure.outcomeGen)") {
            // the newest outcome of the steps before this tab, once per change (a revisit sends nothing)
            let p = app.process, d = app.derotate, m = app.measure
            // every source's generation is recorded on each run, so a revisit finds nothing new; of
            // those that changed, the latest step wins (Process, then Derotate, then Measure)
            let newP = p.savedGen > 0 && p.savedGen != store.processGen
            let newD = d.outcomeFolder != nil && d.outcomeGen != store.derotateGen
            let newM = m.folder != nil && m.outcomeGen != store.measureGen
            store.processGen = p.savedGen
            store.derotateGen = d.outcomeGen
            store.measureGen = m.outcomeGen
            if newP, let s = p.lastSaved {
                await store.openFolder(URL(fileURLWithPath: s).deletingLastPathComponent().path, select: s)
            } else if newP, let f = p.animFolder {
                await store.openFolder(f)
            } else if newD, let f = d.outcomeFolder {
                await store.openFolder(f, select: d.outcomeImage)
            } else if newM, let f = m.folder {
                await store.openFolder(f, select: m.selection)
            }
        }
    }
}
