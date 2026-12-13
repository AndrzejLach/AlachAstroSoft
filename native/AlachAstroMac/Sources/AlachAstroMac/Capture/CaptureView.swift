import AppKit
import SwiftUI

// MARK: - view

struct CaptureView: View {
    @Environment(CaptureStore.self) private var store
    @Environment(AdcStore.self) private var adc
    @Environment(AppModel.self) private var app
    @State private var showInspector = true

    var body: some View {
        NavigationSplitView {
            CaptureSidebar()
                .sidebarTop {
                    Button { Task { await store.refresh() } } label: {
                        Label("Find cameras", systemImage: "arrow.clockwise").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.glass).tint(nil).controlSize(.large)
                    .hint("Find cameras", "Look for cameras again (plug in, or close ASICap)")
                }
                .sidebarColumn()
        } detail: {
            VStack(spacing: 0) {
                CaptureStage()
                .overlay {
                    if !store.isRunning {
                        ContentUnavailableView {
                            Label("Capture", systemImage: "camera.aperture")
                        } description: {
                            Text(store.cameras.isEmpty ? "Looking for cameras…"
                                 : "Live preview straight from the camera. Close ASICap first: only one program can hold the camera.")
                        } actions: {
                            Button(store.opening ? "Opening…" : "Start preview") { Task { await store.acquire("capture") } }
                                .buttonStyle(.glassProminent).alachTint()
                                .disabled(store.selectedID == nil || store.opening)
                        }
                    }
                }
                .overlay(alignment: .topTrailing) { ZoomControls(camera: store.stage, fitRect: nil).padding(14) }
                .overlay(alignment: .topLeading) { if store.isRunning { RateHUD().padding(14) } }
                .overlay(alignment: .bottom) { LiveRecordingHUD() }
                .overlay(alignment: .top) {
                    if let e = store.error { ErrorBanner(text: e) { store.error = nil }.padding(.horizontal, 80) }
                }
                if store.isRunning, store.focus.on {
                    FocusPanel().frame(height: 150).padding(.horizontal, 16).padding(.vertical, 10)
                } else if store.isRunning, adc.isOpen {
                    AdcPanel().frame(height: 180).padding(.horizontal, 16).padding(.vertical, 10)
                } else if store.isRunning {
                    CaptureMeters()
                    .frame(height: 120).padding(.horizontal, 16).padding(.vertical, 10)
                }
            }
            .viewBar(.capture)
            .inspector(isPresented: $showInspector) {
                CaptureInspector().inspectorColumn()
            }
        }
        .navigationTitle("Capture")
        .navigationSubtitle(store.info.map { $0.name } ?? "")
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            ToolbarItemGroup(placement: .primaryAction) {
                if store.isRecording {
                    Button { store.stopRecording() } label: { Label("Stop recording", systemImage: "stop.fill") }
                        .hint("Stop and finish the SER file now")
                } else {
                    Button { Task { await store.record() } } label: { Label("Record", systemImage: "record.circle") }
                        .hint("Record every frame to a SER file in \(store.root)/\(store.target)")
                        .disabled(store.selectedID == nil || store.opening)
                }
                if store.isRunning {
                    Button { Task { if adc.isOpen { await adc.close() }; await store.release(all: true) } } label: { Label("Stop", systemImage: "stop.circle") }
                        .hint("Stop the preview and release the camera")
                } else {
                    Button { Task { await store.acquire("capture") } } label: { Label("Preview", systemImage: "play.circle") }
                        .hint("Open the camera and start the live preview")
                        .disabled(store.selectedID == nil || store.opening)
                }
                Toggle(isOn: Binding(get: { store.focus.on }, set: { store.focus.on = $0 })) {
                    Label("Focus helper", systemImage: "scope")
                }
                .hint("Live focus meter: the sharpest moments of the last 2.5 s, with a focus run to find the best position")
                Toggle(isOn: Binding(get: { app.nightVision }, set: { app.nightVision = $0 })) {
                    Label("Night vision", systemImage: "moon.stars")
                }
                .hint("Red-on-black display that keeps your dark adaptation")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Controls", systemImage: "sidebar.trailing") }
                    .hint("Controls", "Show or hide the panel on the right.")
            }
        }
        .task {
            if store.cameras.isEmpty { await store.refresh() }
            await store.loadPlanets()
            await store.watchUSB()
        }
    }
}
