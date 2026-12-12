import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

/// Pick the capture program's window (Screen Recording permission is needed once).
struct WindowPickerSheet: View {
    @Environment(CollimateStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var pick: CGWindowID?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Live window").font(Theme.brand(18, .semibold))
            if store.needsPermission {
                Label("AlachAstroSoft needs Screen Recording permission to read another app's window.", systemImage: "lock.shield")
                Text("Allow it in System Settings → Privacy & Security → Screen & System Audio Recording, then quit and reopen AlachAstroSoft. If AlachAstroSoft is already switched on there, that permission belongs to an earlier build: remove it with −, reopen the app and allow it again.")
                    .font(.callout).foregroundStyle(.secondary)
                HStack {
                    Button("Open Privacy Settings") { ScreenAccess.openSettings() }
                    Spacer()
                    Button("Try again") { Task { await store.chooseWindow() } }
                }
            } else if store.windows.isEmpty {
                Text("No windows found. Open ASICap with its preview showing, then try again.").foregroundStyle(.secondary)
                Button("Try again") { Task { await store.chooseWindow() } }
            } else {
                Text("Choose the capture program's preview window. It keeps the camera; this app reads the picture a few times a second.")
                    .font(.callout).foregroundStyle(.secondary)
                List(store.windows.filter { !$0.isSimulator }, selection: $pick) { w in
                    HStack {
                        Image(systemName: w.preferred ? "camera.aperture" : "macwindow").foregroundStyle(w.preferred ? Theme.astro : .secondary)
                        VStack(alignment: .leading) {
                            Text(w.app).font(.callout.weight(.medium))
                            if !w.title.isEmpty { Text(w.title).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                        }
                        Spacer()
                        Text("\(Int(w.size.width)) × \(Int(w.size.height))").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                    .tag(w.id)
                }
                .frame(minHeight: 220)
            }
            HStack {
                Button("Practise on a simulator window") {
                    dismiss()
                    Task { await store.openSimulatorWindow() }
                }
                .help("A simulated telescope in a window of this app, read through the same live capture as ASICap")
                .disabled(store.needsPermission)
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Start") {
                    if let id = pick, let w = store.windows.first(where: { $0.id == id }) {
                        dismiss()
                        Task { await store.startLive(w) }
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(pick == nil)
            }
        }
        .padding(20)
        .frame(width: 520)
        .onAppear { pick = store.windows.first(where: \.preferred)?.id }
    }
}
