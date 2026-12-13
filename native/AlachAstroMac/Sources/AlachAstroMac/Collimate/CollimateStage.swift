import AppKit
import SwiftUI

/// The star on the stage with the fitted donut, the region drag layer, the start screen and the notices.
struct CollimateStage: View {
    @Environment(CollimateStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        ImageStage(image: store.image, pixelSize: store.imageSize, camera: store.camera, fitRect: store.donutRect) { cam in
            if let r = store.state?.last, !store.regionMode {
                if let a = r.area, a.count == 4 { AreaOverlay(area: a, camera: cam) }
                if r.ok { DonutOverlay(r: r, camera: cam) }
            }
        }
        .overlay { if store.regionMode { RegionDragLayer() } }
        .overlay {
            if let t = store.telescope, !t.ready, !store.isOpen {
                ContentUnavailableView {
                    Label(t.setup == nil ? "Set up your telescope" : "\(t.profile?.title ?? "This telescope") is not supported",
                          systemImage: t.setup == nil ? "scope" : "nosign")
                } description: {
                    Text(t.message)
                } actions: {
                    Button(t.setup == nil ? "Open Equipment settings" : "Change the telescope") {
                        app.openSettings("scopes")
                    }
                    .buttonStyle(.glassProminent).alachTint()
                }
            } else if !store.isOpen {
                ContentUnavailableView {
                    Label("Collimate", systemImage: "scope")
                } description: {
                    Text((store.telescope?.setup.map { "\($0): \(store.telescope?.profile?.title ?? ""), adjusting the \(store.telescope?.profile?.elements.first?.title.lowercased() ?? "mirror"). " } ?? "")
                         + "Read the camera directly, read ASICap's preview window live, watch the folder it saves snapshots to, or practise on the simulator. Defocus a bright star and centre it.")
                } actions: {
                    HStack {
                        Button("Camera") { Task { await store.startCamera() } }
                            .buttonStyle(.glassProminent).alachTint()
                            .hint("Read the camera directly (close ASICap first)")
                        Button("Live window…") { Task { await store.chooseWindow() } }
                            .buttonStyle(.glass).tint(nil)
                        Button("Watch folder…") { if let p = CollimateStore.accept.choose(prompt: "Open") { Task { await store.openInput(p) } } }
                            .buttonStyle(.glass).tint(nil)
                        Button("Simulator") { Task { await store.openSimulator() } }.buttonStyle(.glass).tint(nil)
                    }
                }
            }
        }
        .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.donutRect).padding(14) }
        .overlay(alignment: .topLeading) { OffsetHUD().padding(14) }
        .overlay(alignment: .bottom) {
            if let g = store.state?.guide, store.isOpen {
                Text(store.state?.advice.map { $0.collimated ? "Collimated. \($0.reason)" : $0.reason } ?? g.text)
                    .font(.callout).lineLimit(2)
                    .padding(.horizontal, 14).padding(.vertical, 8)
                    .glassEffect(.regular, in: .capsule).padding(.bottom, 18)
            }
        }
        .overlay(alignment: .top) {
            VStack(spacing: 6) {
                if let e = store.error { ErrorBanner(text: e) { store.error = nil } }
                ForEach(store.state?.warnings ?? [], id: \.self) { w in
                    Label(w, systemImage: "exclamationmark.triangle").font(.callout).lineLimit(2)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .glassEffect(.regular.tint(Theme.run.opacity(0.3)), in: .capsule)
                }
                if let n = store.notice {
                    Label(n, systemImage: "scope").font(.callout).lineLimit(2)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .glassEffect(.regular, in: .capsule)
                        .onTapGesture { store.notice = nil }
                        .task(id: n) { try? await Task.sleep(for: .seconds(8)); if store.notice == n { store.notice = nil } }
                }
                if let r = store.state?.last, !r.ok, store.isOpen {
                    Label(r.error, systemImage: "eye.slash").font(.callout)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .glassEffect(.regular.tint(Theme.run.opacity(0.3)), in: .capsule)
                }
            }
            .padding(.top, 12).padding(.horizontal, 80)
        }
    }
}
