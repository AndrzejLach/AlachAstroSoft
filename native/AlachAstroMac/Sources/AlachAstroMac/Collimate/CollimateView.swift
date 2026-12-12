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
            CollimateSidebar().sidebarColumn()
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
            ToolbarItemGroup(placement: .navigation) {
                Button { Task { await store.startCamera() } } label: {
                    Label("Camera", systemImage: "camera.aperture")
                }
                .hint("Read the camera directly (the Capture tab's camera; close ASICap first)")
                Button { Task { await store.chooseWindow() } } label: {
                    Label("Live window", systemImage: "macwindow.badge.plus")
                }
                .hint("Read the capture program's preview window live (ASICap keeps the camera)")
                Button { if let d = chooseFolder(prompt: "Watch") { Task { await store.openFolder(d) } } } label: {
                    Label("Watch folder", systemImage: "folder.badge.gearshape")
                }
                .hint("Watch the folder your capture software saves snapshots to (ASICap, FireCapture)")
            }
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                Button { if let f = chooseFile(types: ["png", "tif", "tiff", "fits", "fit", "jpg", "ser", "avi"]) { Task { await store.analyse(f) } } } label: {
                    Label("Add frame", systemImage: "photo.badge.plus")
                }
                .hint("Measure one saved frame or a short SER/AVI capture now")
                .disabled(store.state?.source.isEmpty ?? true)
                Button { Task { await store.openSimulator() } } label: { Label("Simulator", systemImage: "cube.transparent") }
                    .hint("Practise on a simulated telescope with a hidden, random rig")
                Toggle(isOn: Binding(get: { app.nightVision }, set: { app.nightVision = $0 })) {
                    Label("Night vision", systemImage: "moon.stars")
                }
                .hint("Red-on-black display that keeps your dark adaptation")
                Button { Task { await store.close() } } label: { Label("Stop", systemImage: "stop.circle") }
                    .hint("Stop watching (the session log stays in <folder>/collimation)")
                    .disabled(!store.isOpen)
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
