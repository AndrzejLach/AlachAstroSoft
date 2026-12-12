import AppKit
import SwiftUI

/// The folder's images (left): click one to simulate it; the match score once fitted.
struct SimFileList: View {
    @Environment(SimulationStore.self) private var store

    var body: some View {
        List(selection: Binding(get: { store.path }, set: { p in if let p, p != store.path { Task { await store.open(p) } } })) {
            Section(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Images") {
                ForEach(store.files) { f in
                    HStack {
                        Label(f.name, systemImage: f.measured ? "photo" : "questionmark.circle").lineLimit(1)
                        Spacer()
                        if let m = store.matches[f.path] {
                            Text(String(format: "%.3f", m)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        }
                    }
                    .hint(f.measured ? f.name : (f.reason ?? "not measured"))
                    .tag(f.path)
                }
            }
        }
        .overlay {
            if store.files.isEmpty {
                ContentUnavailableView {
                    Label("No images", systemImage: "square.split.2x1")
                } description: {
                    Text("Open a folder of measured images. The last result of Measure, Derotate or Process opens here by itself.")
                } actions: {
                    Button("Open folder…") { if let d = chooseFolder() { Task { await store.openFolder(d) } } }
                        .buttonStyle(.glassProminent).alachTint()
                }
            }
        }
    }
}
