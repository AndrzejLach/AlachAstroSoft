import AppKit
import SwiftUI

/// The folder's images (left): click one to simulate it; the match score once fitted.
struct SimFileList: View {
    @Environment(SimulationStore.self) private var store

    var body: some View {
        List(selection: Binding(get: { store.moment != nil ? "moment" : store.path },
                                set: { p in if let p, p != "moment", p != store.path || store.moment != nil { Task { await store.open(p) } } })) {
            if let m = store.moment {
                Section("Moment") {
                    Label(m.title, systemImage: "clock").lineLimit(2)
                        .hint("The planet at a moment from Ephemeris (no image). Click an image below to compare one.")
                        .tag("moment")
                }
            }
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
            if store.files.isEmpty && store.moment == nil {
                ContentUnavailableView {
                    Label("No images", systemImage: "square.split.2x1")
                } description: {
                    Text("Open a folder of measured images. The last result of Measure, Derotate or Process opens here by itself.")
                } actions: {
                    Button("Open…") { if let p = SimulationStore.accept.choose(prompt: "Open") { Task { await store.openInput(p) } } }
                        .buttonStyle(.glassProminent).alachTint()
                }
            }
        }
    }
}
