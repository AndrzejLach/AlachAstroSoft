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
                .sidebarTop {
                    OpenControl(title: "Open images…", accept: ProcessStore.accept, current: store.folder ?? store.path,
                                hint: "One image, or a folder of images (derotated results, maps). You can also drop it on this panel.") { p in
                        Task { await store.openInput(p) }
                    }
                }
                .openDrop(ProcessStore.accept) { p in Task { await store.openInput(p) } }
                .sidebarColumn()
        } detail: {
            ProcessStage()
                .viewBar(.process) { p in Task { await store.openFolder(p) } }
                .inspector(isPresented: $showInspector) {
                    RecipeInspector().inspectorColumn()
                }
        }
        .navigationTitle(store.path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Process")
        .navigationSubtitle(store.path == nil ? "" : store.unchanged ? "Original — no step on" : "Recipe: \(store.recipeName)")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Menu {
                    ForEach(store.meta?.builtins ?? [], id: \.self) { b in Button(b) { Task { await store.useBuiltin(b) } } }
                    Divider()
                    Button("Load recipe…") { Task { await store.loadRecipe() } }
                    Button("Save recipe…") { Task { await store.saveRecipe() } }
                } label: { Label("Recipe", systemImage: "slider.horizontal.3") }
                .hint("Recipe", "Start from a built-in recipe, or load and save your own: every tool and value in one file.")
                Toggle(isOn: $store.showHistogram) { Label("Histogram", systemImage: "chart.bar.xaxis") }
                    .hint("Histogram", "R, G, B and brightness of what is shown, with the share of pixels clipped to black or white.")
                Toggle(isOn: $store.showOriginal) { Label("Show original", systemImage: "rectangle.lefthalf.inset.filled") }
                    .disabled(store.path == nil)
                    .hint("Show original", "Compare with the image before processing.")
                Button { store.undo() } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                    .keyboardShortcut("z").disabled(!store.canUndo).hint("Undo  ⌘Z", "Take back the last change to the recipe.")
                Button { store.redo() } label: { Label("Redo", systemImage: "arrow.uturn.forward") }
                    .keyboardShortcut("z", modifiers: [.command, .shift]).disabled(!store.canRedo).hint("Redo  ⇧⌘Z", "Put back the change you undid.")
                Button { Task { await store.saveImage() } } label: { Label("Save image", systemImage: "square.and.arrow.down") }
                    .disabled(store.path == nil)
                    .keyboardShortcut("s")
                    .hint("Save image  ⌘S", "Writes a new _proc version in the format and folder set at the bottom of the tools panel. The original never changes.")
                Button { Task { await store.applyToFolder() } } label: { Label("Apply to folder", systemImage: "square.stack.3d.down.right") }
                    .disabled(store.path == nil || store.job?.running == true)
                    .hint("Apply to folder", "Process every image in this folder with the current recipe, saved in the same format and folder as Save.")
                Button { showAnimation.toggle(); Task { await store.refreshAnimation() } } label: { Label("Animation", systemImage: "film.stack") }
                    .disabled(store.animFolder == nil)
                    .hint("Animation", "Make an animation from this folder's processed images (after Apply to folder).")
                    .popover(isPresented: $showAnimation, arrowEdge: .bottom) { AnimationPanel().frame(width: 340) }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.autoAll() } } label: { Label("Auto all", systemImage: "wand.and.stars") }
                    .labelStyle(.titleAndIcon)
                    .hint("Auto all", "Set every tool from the image: noise, seeing and brightness.")   // plain: Auto in the inspector is the accent
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Recipe", systemImage: "sidebar.trailing") }
                    .hint("Tools panel", "Show or hide the panel with the tools.")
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
