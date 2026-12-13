import AppKit
import SwiftUI

/// The folder's images (left): click one to open it.
struct ProcessFileList: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        List(selection: Binding(get: { store.path }, set: { p in if let p, p != store.path { Task { await store.openImage(p) } } })) {
            Section(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Images") {
                ForEach(store.files, id: \.self) { f in
                    Label(URL(fileURLWithPath: f).lastPathComponent, systemImage: "photo").tag(f).lineLimit(1)
                }
            }
        }
        .overlay {
            if store.files.isEmpty {
                ContentUnavailableView {
                    Label("No images", systemImage: "photo.on.rectangle")
                } description: {
                    Text("Open an image or a folder of derotated images.")
                } actions: {
                    Button("Open…") { if let p = ProcessStore.accept.choose(prompt: "Open") { Task { await store.openInput(p) } } }
                        .buttonStyle(.glassProminent).alachTint()
                }
            }
        }
    }
}
