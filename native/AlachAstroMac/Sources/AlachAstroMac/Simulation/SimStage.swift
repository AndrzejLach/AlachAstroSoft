import AppKit
import SwiftUI

/// The compare modes on one camera, so zoom and pan always stay in step:
/// side by side (two stages), blink, swipe and overlay (one stage each).
struct SimStage: View {
    @Environment(SimulationStore.self) private var store

    var body: some View {
        content
            .background(Theme.line)
            .overlay(alignment: .topTrailing) { ZoomControls(camera: store.camera, fitRect: store.fitRect).padding(14) }
            .overlay(alignment: .bottom) {
                HStack(spacing: 8) {
                    if store.rendering { ProgressView().controlSize(.mini) }
                    Text(store.status).font(.callout).lineLimit(1)
                }
                .padding(.horizontal, 14).padding(.vertical, 8)
                .glassEffect(.regular, in: .capsule)
                .padding(.bottom, 18)
            }
            .overlay(alignment: .top) { if let e = store.error { ErrorBanner(text: e) { store.error = nil } } }
            .onChange(of: store.camera.scale, initial: true) { _, z in store.zoomChanged(z) }
            .task(id: "\(store.mode)/\(store.blinkSecs)") {
                guard store.mode == "blink" else { return }
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(store.blinkSecs))
                    if !Task.isCancelled { store.blinkSim.toggle() }
                }
            }
    }

    @ViewBuilder private var content: some View {
        let img = store.shown?.image, sim = store.shown?.sim
        if let m = store.moment {   // no image: only the simulation (compare modes need one)
            stage(sim, title: m.title, drives: true, isSim: true, alone: true)
        } else {
        switch store.mode {
        case "blink":
            let up = store.blinkSim || store.holdSim
            stage(up ? sim : img, title: up ? "Simulation" : "Image", drives: true, handlers: holdSpace, isSim: up)
        case "swipe":
            stage(img, title: store.dividerHorizontal ? "Image ↑  ·  Simulation ↓" : "Image  |  Simulation",
                  drives: true, handlers: swipeHandlers, swipe: true)
        case "overlay":
            stage(img, title: "Image with the simulation's outlines", drives: true, overlayMode: true)
        default:
            HStack(spacing: 1) {   // equal panes: the left one sets the shared camera's size
                stage(store.swapped ? sim : img, title: store.swapped ? "Simulation" : "Image", drives: true,
                      isSim: store.swapped)
                stage(store.swapped ? img : sim, title: store.swapped ? "Image" : "Simulation", drives: false,
                      isSim: !store.swapped)
            }
        }
        }
    }

    /// Blink: hold Space to keep the simulation up.
    private var holdSpace: StageHandlers {
        var h = StageHandlers()
        h.key = { e in
            guard e.keyCode == 49 else { return false }
            store.holdSim = true
            return true
        }
        h.keyUp = { e in
            guard e.keyCode == 49 else { return false }
            store.holdSim = false
            return true
        }
        return h
    }

    /// Swipe: drag moves the divider, ← → (↑ ↓ when horizontal) nudge it, ⇧ by 10 px.
    private var swipeHandlers: StageHandlers {
        var h = StageHandlers()
        h.canDrag = { true }
        h.drag = { d in store.moveDivider(by: Double(store.dividerHorizontal ? d.height : d.width)) }
        h.key = { e in
            let step = e.modifierFlags.contains(.shift) ? 10.0 : 1.0
            switch e.keyCode {
            case 123 where !store.dividerHorizontal, 126 where store.dividerHorizontal: store.moveDivider(by: -step); return true
            case 124 where !store.dividerHorizontal, 125 where store.dividerHorizontal: store.moveDivider(by: step); return true
            default: return false
            }
        }
        return h
    }

    private func stage(_ image: NSImage?, title: String, drives: Bool, handlers: StageHandlers = StageHandlers(),
                       swipe: Bool = false, overlayMode: Bool = false, isSim: Bool = false,
                       alone: Bool = false) -> some View {
        // the outlines go on the pictures chosen (overlay: always; swipe: across both halves; a moment: its one)
        let lined = overlayMode || (store.showOutlines && alone) || (store.showOutlines
            && (swipe || store.outlinesOn == "both" || (store.outlinesOn == "simulation") == isSim))
        return ImageStage(image: image, pixelSize: store.camera.imageSize, camera: store.camera, fitRect: store.fitRect,
                   handlers: handlers, drivesCamera: drives, smooth: isSim) { cam in
            ZStack {
                if swipe, let sim = store.shown?.sim {
                    SimPicture(image: sim, size: store.camera.imageSize, xform: cam.xform,
                               clip: store.dividerAt, horizontal: store.dividerHorizontal)
                }
                if overlayMode, store.blend > 0, let sim = store.shown?.sim {
                    SimPicture(image: sim, size: store.camera.imageSize, xform: cam.xform).opacity(store.blend)
                }
                if lined, let o = store.shown?.reply.outlines {
                    SimOutlineLayer(outlines: o, xform: cam.xform, layers: store.layers, labels: overlayMode)
                }
            }
        }
        .overlay(alignment: .topLeading) {
            Text(title).font(Theme.brand(12, .medium))
                .padding(.horizontal, 12).padding(.vertical, 6)
                .glassEffect(.regular, in: .capsule)
                .padding(14)
        }
    }
}
