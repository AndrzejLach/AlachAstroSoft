import AppKit
import SwiftUI

struct CaptureSidebar: View {
    @Environment(CaptureStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        List {
            Section("Camera") {
                ForEach(store.cameras) { c in
                    Button {
                        Task {
                            if store.isRunning, c.id != store.selectedID { await store.acquire("capture", camera: c.id) }
                            else { store.selectedID = c.id }
                        }
                    } label: {
                        HStack {
                            Image(systemName: c.simulated ? "cube.transparent" : "camera")
                            VStack(alignment: .leading) {
                                Text(c.name).lineLimit(1)
                                Text("\(c.maxWidth) × \(c.maxHeight) · \(String(format: "%.2f", c.pixelUm)) µm · \(c.bayer ?? "mono")")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if c.id == store.selectedID { Image(systemName: "checkmark").foregroundStyle(Theme.astro) }
                        }
                    }
                    .buttonStyle(.plain)
                }
                ForEach(store.sdkDownloads.sorted { $0.key.rawValue < $1.key.rawValue }, id: \.key) { _, note in
                    Label(note, systemImage: "arrow.down.circle").font(.caption).foregroundStyle(.secondary)
                }
                if let n = store.sdkNote { Text(n).font(.caption).foregroundStyle(.secondary) }
            }
            if store.isRunning {
                Section("Now") { CaptureNowRows() }
            }
            if !store.recordings.isEmpty {
                Section("Recorded") {
                    ForEach(store.recordings, id: \.path) { r in
                        Button { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: r.path)]) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(URL(fileURLWithPath: r.path).lastPathComponent).lineLimit(1).truncationMode(.middle)
                                Text("\(r.frames) frames · \(String(format: "%.0f s", r.seconds))" + (r.dropped > 0 ? " · \(r.dropped) dropped" : ""))
                                    .font(.caption.monospacedDigit()).foregroundStyle(r.dropped > 0 || r.error != nil ? Theme.run : .secondary)
                                if let n = store.ingestNotes[r.path] { Text(n).font(.caption).foregroundStyle(.secondary).lineLimit(2) }
                            }
                        }
                        .buttonStyle(.plain)
                        .hint("Show in Finder")
                    }
                    // hand-off to the night's steps: the folder of the newest recording (ux-audit F2)
                    if let last = store.recordings.first {
                        Button {
                            let night = URL(fileURLWithPath: last.path).deletingLastPathComponent().path
                            Task { await app.session.open(night); app.select(.night) }
                        } label: {
                            Label("Stack tonight's captures…", systemImage: "arrow.right.circle")
                        }
                        .hint("Open this folder as the night session (Develop → Session): stack, measure and derotate it")
                    }
                }
            }
        }
    }
}
