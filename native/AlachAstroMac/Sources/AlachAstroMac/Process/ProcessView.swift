import AppKit
import SwiftUI

// MARK: - view

struct ProcessView: View {
    @Environment(ProcessStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true
    @State private var showAnimation = false

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            ProcessFileList()
                .navigationSplitViewColumnWidth(min: 220, ideal: 260)
        } detail: {
            ProcessStage()
                .nightStep(.process) { p in Task { await store.openFolder(p) } }
                .inspector(isPresented: $showInspector) {
                    RecipeInspector().inspectorColumnWidth(min: 340, ideal: 400, max: 520)
                }
        }
        .navigationTitle(store.path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Process")
        .navigationSubtitle(store.path == nil ? "" : store.unchanged ? "Original — no step on" : "Recipe: \(store.recipeName)")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Menu {
                    Button("Open image…") { if let f = chooseFile(types: ["tif", "tiff", "png", "fits", "fit"]) { store.folder = nil; store.files = [f]; Task { await store.openImage(f) } } }
                    Button("Open folder…") { if let d = chooseFolder() { Task { await store.openFolder(d) } } }
                } label: { Label("Open", systemImage: "folder") }
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Menu {
                    ForEach(store.meta?.builtins ?? [], id: \.self) { b in Button(b) { Task { await store.useBuiltin(b) } } }
                    Divider()
                    Button("Load recipe…") { Task { await store.loadRecipe() } }
                    Button("Save recipe…") { Task { await store.saveRecipe() } }
                } label: { Label("Recipe", systemImage: "slider.horizontal.3") }
                Toggle(isOn: $store.showHistogram) { Label("Histogram", systemImage: "chart.bar.xaxis") }
                    .help("R, G, B and luminance histogram of what is shown (sqrt counts)")
                Toggle(isOn: $store.showOriginal) { Label("Show original", systemImage: "rectangle.lefthalf.inset.filled") }
                    .disabled(store.path == nil)
                Button { store.undo() } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                    .keyboardShortcut("z").disabled(!store.canUndo).help("Undo the last recipe change (⌘Z)")
                Button { store.redo() } label: { Label("Redo", systemImage: "arrow.uturn.forward") }
                    .keyboardShortcut("z", modifiers: [.command, .shift]).disabled(!store.canRedo).help("Redo (⇧⌘Z)")
                Button { Task { await store.saveImage() } } label: { Label("Save image", systemImage: "square.and.arrow.down") }
                    .disabled(store.path == nil)
                    .keyboardShortcut("s")
                    .help("Write a new _proc version beside the image (⌘S); the original never changes")
                Button { Task { await store.applyToFolder() } } label: { Label("Apply to folder", systemImage: "square.stack.3d.down.right") }
                    .disabled(store.path == nil || store.job?.running == true)
                Button { showAnimation.toggle(); Task { await store.refreshAnimation() } } label: { Label("Animation", systemImage: "film.stack") }
                    .disabled(store.animFolder == nil)
                    .help("Make an animation of this folder's processed images (after Apply to folder)")
                    .popover(isPresented: $showAnimation, arrowEdge: .bottom) { AnimationPanel().frame(width: 340) }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.autoAll() } } label: { Label("Auto all", systemImage: "wand.and.stars") }
                    .labelStyle(.titleAndIcon)
                    .help("Set every step from the image (noise, seeing, brightness)")
                    .buttonStyle(.glassProminent).tint(Theme.astro)
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Recipe", systemImage: "sidebar.trailing") }
            }
        }
        .task {
            await store.loadMeta()
            // load the previous step's outcome: what Derotate saved last, again whenever it changed
            let d = app.derotate
            if let f = d.outcomeFolder, d.outcomeGen != store.handedGen {
                store.handedGen = d.outcomeGen
                let before = store.folder
                await store.openFolder(f, select: d.outcomeImage)
                if before != nil, before != f {
                    app.session.notes[.process] = Handoff(text: "Opened what Derotate just saved (\(URL(fileURLWithPath: f).lastPathComponent))", previous: before)
                }
            } else if let f = app.session.take(.process), f != store.folder {
                await store.openFolder(f)
            } else if store.path == nil, let d = app.derotate.folder.map({ $0 + "/derotated" }), d != store.triedFolder,
                      FileManager.default.fileExists(atPath: d) {
                store.triedFolder = d   // once: a folder without images is not listed again on every visit
                await store.openFolder(d)
            }
        }
    }
}
