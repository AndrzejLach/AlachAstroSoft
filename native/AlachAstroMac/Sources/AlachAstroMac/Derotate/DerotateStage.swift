import AppKit
import SwiftUI

/// The stage: a frame, a derotation result, a map or the globe, with the job, error and what-is-shown labels.
struct DerotateStage: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        Group {
            if store.mapOnStage == "globe" {
                GlobeStage(model: store.globe)
            } else {
                ImageStage(image: store.image, pixelSize: store.imageSize, camera: store.camera, fitRect: store.fitRect) { cam in
                    if let limb = store.limb {
                        LimbLayer(points: limb, camera: cam)
                    }
                }
                .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.fitRect).padding(14) }
            }
        }
        .overlay(alignment: .bottom) {
            if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
        }
        .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
        .overlay(alignment: .topLeading) {
            if let c = store.colourOnStage {
                Text(c.contains("_preview") ? "Colour · preview" : "Colour · raw")
                    .font(Theme.brand(12, .medium))
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassEffect(.regular, in: .capsule)
                    .padding(14)
            } else if let p = store.mapOnStage {
                Text("Map · \(store.uvirRoot != nil && store.hasMapKinds ? store.mapKind + " · " : "")\(DerotateStore.mapNames[p] ?? p)")
                    .font(Theme.brand(12, .medium))
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassEffect(.regular, in: .capsule)
                    .padding(14)
            } else if !store.resultKinds.isEmpty {
                Text(store.showRaw || !store.resultKinds.contains("preview") ? "Result · raw" : "Result · preview")
                    .font(Theme.brand(12, .medium))
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassEffect(.regular, in: .capsule)
                    .padding(14)
            }
        }
    }
}
