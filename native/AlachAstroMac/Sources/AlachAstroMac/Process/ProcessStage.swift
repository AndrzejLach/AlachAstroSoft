import AppKit
import SwiftUI

/// The processed (or original) image with its label, status or job, error and histogram.
struct ProcessStage: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        ImageStage(image: store.shown, pixelSize: store.camera.imageSize, camera: store.camera, fitRect: store.fitRect) { cam in
            if let f = store.frameInfo, f.enabled, !store.framedOnStage, !store.showOriginal { FrameOutline(info: f, camera: cam) }
        }
            .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.fitRect).padding(14) }
            .overlay(alignment: .topLeading) {
                HStack(spacing: 8) {
                    Text(store.showOriginal ? "Original" : store.beforeFinish ? "Before Finish" : store.framedOnStage ? "Framed" : "Processed").font(Theme.brand(12, .medium))
                    if store.rendering { ProgressView().controlSize(.mini) }
                }
                .padding(.horizontal, 12).padding(.vertical, 6)
                .glassEffect(.regular, in: .capsule)
                .padding(14)
            }
            .overlay(alignment: .bottom) {
                if let j = store.job { JobProgressView(job: j) { store.cancel() }.padding(.bottom, 18) }
                else {
                    HStack(spacing: 10) {
                        Text(store.status).font(.callout).lineLimit(1)
                        if let f = store.revealable {
                            Button("Reveal in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: f)]) }
                                .buttonStyle(.link).font(.callout)
                        }
                    }
                        .padding(.horizontal, 14).padding(.vertical, 8)
                        .glassEffect(.regular, in: .capsule)
                        .padding(.bottom, 18)
                }
            }
            .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
            .overlay(alignment: .bottomLeading) {
                if store.showHistogram, let h = store.histogram {
                    HistogramPanel(h: h, original: store.showOriginal).padding(14).padding(.bottom, 44)
                }
            }
    }
}
