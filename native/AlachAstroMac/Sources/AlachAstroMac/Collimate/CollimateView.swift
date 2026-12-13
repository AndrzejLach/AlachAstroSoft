import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

// MARK: - view

struct CollimateView: View {
    @Environment(CollimateStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    var body: some View {
        NavigationSplitView {
            CollimateSidebar()
                .sidebarTop { CollimateSources() }
                .openDrop(CollimateStore.accept) { p in Task { await store.openInput(p) } }
                .sidebarColumn()
        } detail: {
            VStack(spacing: 0) {
                CollimateStage()
                if let s = store.state, s.history.count > 1 {
                    ConvergenceChart(points: s.history, tolerance: s.options.tolerance, marks: s.segments.dropFirst().map(\.started))
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("Collimation offset over time")
                        .accessibilityValue("\(s.history.count) readings")
                        .frame(height: 140).padding(.horizontal, 16).padding(.vertical, 10)
                }
            }
            .viewBar(.collimate)
            .inspector(isPresented: $showInspector) {
                CollimateInspector().inspectorColumn()
            }
        }
        .sheet(isPresented: Binding(get: { store.showWindowPicker }, set: { store.showWindowPicker = $0 })) {
            WindowPickerSheet().environment(store)
        }
        .navigationTitle("Collimate")
        .navigationSubtitle(subtitle)
        .task(id: app.equipment.revision) {
            await store.setupChanged(revision: app.equipment.revision)
        }
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Toggle(isOn: Binding(get: { app.nightVision }, set: { app.nightVision = $0 })) {
                    Label("Night vision", systemImage: "moon.stars")
                }
                .hint("Red-on-black display that keeps your dark adaptation")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Advice", systemImage: "sidebar.trailing") }
                    .hint("Advice", "Show or hide the panel on the right.")
            }
        }
    }

    private var subtitle: String {
        guard let s = store.state, !s.source.isEmpty else { return "" }
        if s.source == "simulator" { return "Simulator" }
        if s.source == "stream" {
            if store.usingCamera { return "Camera · \(store.capture?.info?.name ?? "")" }
            return store.liveWindow.map { "Live · \($0.app)" } ?? "Live"
        }
        return s.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""
    }
}

/// Collimate's sources at the top of the left panel: the camera, a live window, the simulator, and the
/// shared open control (a folder to watch, or one frame / short SER/AVI to measure now).
struct CollimateSources: View {
    @Environment(CollimateStore.self) private var store

    var body: some View {
        HStack(spacing: 6) {
            Button { Task { await store.startCamera() } } label: { Label("Camera", systemImage: "camera.aperture").frame(maxWidth: .infinity) }
                .hint("Camera", "Read the camera directly (the Capture tab's camera; close ASICap first)")
            Button { Task { await store.chooseWindow() } } label: { Label("Live", systemImage: "macwindow.badge.plus").frame(maxWidth: .infinity) }
                .hint("Live window", "Read the capture program's preview window live (ASICap keeps the camera)")
            Button { Task { await store.openSimulator() } } label: { Label("Sim", systemImage: "cube.transparent").frame(maxWidth: .infinity) }
                .hint("Simulator", "Practise on a simulated telescope with a hidden, random rig")
        }
        .buttonStyle(.glass).tint(nil)
        .labelStyle(.titleAndIcon)
        .font(.callout)
        .controlSize(.regular)
        OpenControl(title: "Watch folder or open frame…", accept: CollimateStore.accept,
                    current: store.state?.source == "folder" ? store.state?.folder : nil,
                    hint: "A folder: watch where your capture software saves snapshots (ASICap, FireCapture). A frame or short SER/AVI: measure it now. You can also drop it on this panel.") { p in
            Task { await store.openInput(p) }
        }
        if store.isOpen {
            Button { Task { await store.close() } } label: { Label("Stop", systemImage: "stop.circle").frame(maxWidth: .infinity) }
                .buttonStyle(.glass).tint(nil)
                .hint("Stop", "Stop watching (the session log stays in <folder>/collimation)")
        }
    }
}
