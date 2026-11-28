import AppKit
import SwiftUI

/// Pixel-exact image camera: view = (px + 0.5) * scale + offset, where pixel centres sit at
/// integer coordinates (project convention: origin at the centre of the top-left pixel).
@MainActor @Observable
final class StageCamera {
    var scale: CGFloat = 1          // view points per image pixel
    var offset: CGPoint = .zero     // view position of the image's outer top-left corner
    var imageSize: CGSize = .zero
    /// Set by the stage's AppKit view on every resize (keeps the view centre fixed).
    var viewSize: CGSize = .zero {
        didSet {
            guard viewSize != oldValue, viewSize.width > 0 else { return }
            if let r = pendingFit { pendingFit = nil; fit(r) }
            else if oldValue.width > 0 {
                offset.x += (viewSize.width - oldValue.width) / 2
                offset.y += (viewSize.height - oldValue.height) / 2
            }
        }
    }
    private var pendingFit: CGRect??

    func toView(_ x: Double, _ y: Double) -> CGPoint {
        CGPoint(x: (x + 0.5) * scale + offset.x, y: (y + 0.5) * scale + offset.y)
    }

    func toImage(_ p: CGPoint) -> CGPoint {
        CGPoint(x: (p.x - offset.x) / scale - 0.5, y: (p.y - offset.y) / scale - 0.5)
    }

    /// Fit a rectangle given in image pixels (default: the whole image).
    func fit(_ rect: CGRect? = nil, margin: CGFloat = 0.92) {
        if ProcessInfo.processInfo.environment["DEROT_DEBUG"] != nil {
            FileHandle.standardError.write(Data("fit: view \(viewSize) image \(imageSize) rect \(String(describing: rect))\n".utf8))
        }
        guard viewSize.width > 0, imageSize.width > 0 else { pendingFit = .some(rect); return }
        let r = rect ?? CGRect(x: -0.5, y: -0.5, width: imageSize.width, height: imageSize.height)
        scale = min(viewSize.width / r.width, viewSize.height / r.height) * margin
        offset = CGPoint(x: viewSize.width / 2 - (r.midX + 0.5) * scale,
                         y: viewSize.height / 2 - (r.midY + 0.5) * scale)
    }

    /// Zoom keeping the image point under `anchor` (view coordinates) fixed.
    func zoom(by factor: CGFloat, at anchor: CGPoint? = nil) {
        let a = anchor ?? CGPoint(x: viewSize.width / 2, y: viewSize.height / 2)
        let p = toImage(a)
        scale = min(max(scale * factor, 0.05), 64)
        offset = CGPoint(x: a.x - (p.x + 0.5) * scale, y: a.y - (p.y + 0.5) * scale)
    }

    /// 1 image pixel = 1 screen pixel.
    func actualPixels(backing: CGFloat) { zoom(by: (1 / backing) / scale) }

    func pan(_ d: CGSize) { offset.x += d.width; offset.y += d.height }

    /// A Sendable snapshot of the mapping, for Canvas renderers.
    var xform: StageXform { StageXform(scale: scale, offset: offset) }

    /// Screen pixels per point of the stage's window (set by the stage view).
    var backing: CGFloat = 2
    var percent: Int { Int((scale * backing * 100).rounded()) }
}

struct StageXform: Sendable {
    let scale: CGFloat
    let offset: CGPoint
    func toView(_ x: Double, _ y: Double) -> CGPoint {
        CGPoint(x: (x + 0.5) * scale + offset.x, y: (y + 0.5) * scale + offset.y)
    }
}

/// What the stage reports to its owner. Deltas are in image pixels.
struct StageHandlers {
    var drag: ((CGSize) -> Void)?             // left-drag (when it returns true from `canDrag`)
    var canDrag: (() -> Bool)?
    var shiftScroll: ((CGFloat) -> Void)?     // ⇧-scroll, +1 / -1 per notch
    var key: ((NSEvent) -> Bool)?             // return true if handled
}

/// An image with overlay layers drawn on top, plus zoom/pan and editing input.
/// Wheel = zoom (mouse) / pan (trackpad), pinch = zoom, ⌥-drag / right- or middle-drag = pan,
/// double-click = fit. ⌘9 fit and ⌘0 100 % are handled here too.
struct ImageStage<Overlay: View>: View {
    let image: NSImage?
    let pixelSize: CGSize
    let camera: StageCamera
    var fitRect: CGRect?
    var handlers = StageHandlers()
    @ViewBuilder var overlay: (StageCamera) -> Overlay

    var body: some View {
        ZStack {
                Theme.plate
                let t = camera.xform
                let size = pixelSize
                if let image {
                    let img = Image(nsImage: image).interpolation(t.scale >= 2 ? .none : .high)
                    Canvas { ctx, _ in
                        let r = CGRect(origin: t.offset,
                                       size: CGSize(width: size.width * t.scale, height: size.height * t.scale))
                        ctx.draw(img, in: r)
                    }
                }
                overlay(camera).allowsHitTesting(false)
                StageInput(camera: camera, fitRect: fitRect, handlers: handlers)
        }
        .clipped()
    }
}

/// Transparent AppKit view that collects mouse, scroll, pinch and key events.
private struct StageInput: NSViewRepresentable {
    let camera: StageCamera
    let fitRect: CGRect?
    let handlers: StageHandlers

    func makeNSView(context: Context) -> InputView { InputView() }

    func updateNSView(_ v: InputView, context: Context) {
        v.camera = camera
        if v.bounds.width > 0, camera.viewSize != v.bounds.size { camera.viewSize = v.bounds.size }
        v.fitRect = fitRect
        v.handlers = handlers
    }

    final class InputView: NSView {
        var camera: StageCamera?
        var fitRect: CGRect?
        var handlers = StageHandlers()
        private var last: CGPoint?
        private var panning = false

        override var isFlipped: Bool { true }
        override var acceptsFirstResponder: Bool { true }
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

        override func setFrameSize(_ newSize: NSSize) {
            super.setFrameSize(newSize)
            camera?.viewSize = newSize
            if let b = window?.backingScaleFactor { camera?.backing = b }
        }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            DispatchQueue.main.async { [weak self] in self?.window?.makeFirstResponder(self) }
        }

        private func loc(_ e: NSEvent) -> CGPoint { convert(e.locationInWindow, from: nil) }

        override func mouseDown(with e: NSEvent) {
            window?.makeFirstResponder(self)
            if e.clickCount == 2 { camera?.fit(fitRect); return }
            last = loc(e)
            panning = e.modifierFlags.contains(.option) || !(handlers.canDrag?() ?? false)
            if panning { NSCursor.closedHand.push() }
        }

        override func mouseDragged(with e: NSEvent) {
            guard let camera, let l = last else { return }
            let p = loc(e)
            let d = CGSize(width: p.x - l.x, height: p.y - l.y)
            last = p
            if panning { camera.pan(d) } else {
                handlers.drag?(CGSize(width: d.width / camera.scale, height: d.height / camera.scale))
            }
        }

        override func mouseUp(with e: NSEvent) {
            if panning { NSCursor.pop() }
            last = nil
            panning = false
        }

        override func rightMouseDown(with e: NSEvent) { last = loc(e) }
        override func rightMouseDragged(with e: NSEvent) { panDrag(e) }
        override func otherMouseDown(with e: NSEvent) { last = loc(e) }
        override func otherMouseDragged(with e: NSEvent) { panDrag(e) }

        private func panDrag(_ e: NSEvent) {
            guard let l = last else { return }
            let p = loc(e)
            camera?.pan(CGSize(width: p.x - l.x, height: p.y - l.y))
            last = p
        }

        override func scrollWheel(with e: NSEvent) {
            guard let camera else { return }
            if e.modifierFlags.contains(.shift), let f = handlers.shiftScroll {
                // ⇧ turns vertical scroll into horizontal on mice; take whichever moved.
                let d = abs(e.scrollingDeltaY) > abs(e.scrollingDeltaX) ? e.scrollingDeltaY : e.scrollingDeltaX
                if d != 0 { f(d > 0 ? 1 : -1) }
                return
            }
            if e.hasPreciseScrollingDeltas && !e.modifierFlags.contains(.command) {
                camera.pan(CGSize(width: e.scrollingDeltaX, height: e.scrollingDeltaY))
            } else {
                let d = e.hasPreciseScrollingDeltas ? e.scrollingDeltaY / 50 : e.scrollingDeltaY / 4
                camera.zoom(by: pow(1.25, d), at: loc(e))
            }
        }

        override func magnify(with e: NSEvent) { camera?.zoom(by: 1 + e.magnification, at: loc(e)) }

        override func keyDown(with e: NSEvent) {
            if e.modifierFlags.contains(.command) {
                switch e.charactersIgnoringModifiers {
                case "9": camera?.fit(fitRect); return
                case "0": camera?.actualPixels(backing: window?.backingScaleFactor ?? 2); return
                case "=", "+": camera?.zoom(by: 1.25); return
                case "-": camera?.zoom(by: 0.8); return
                default: break
                }
            }
            if handlers.key?(e) == true { return }
            super.keyDown(with: e)
        }
    }
}

/// Floating glass zoom controls for any stage.
struct ZoomControls: View {
    let camera: StageCamera
    var fitRect: CGRect?

    var body: some View {
        GlassEffectContainer(spacing: 6) {
            VStack(spacing: 6) {
                button("plus.magnifyingglass", "Zoom in (⌘+)") { camera.zoom(by: 1.25) }
                button("minus.magnifyingglass", "Zoom out (⌘−)") { camera.zoom(by: 0.8) }
                button("scope", "Fit planet (⌘9)") { camera.fit(fitRect) }
                button("1.magnifyingglass", "Actual pixels (⌘0)") {
                    camera.actualPixels(backing: camera.backing)
                }
                Text("\(camera.percent) %")
                    .font(Theme.brand(11, .medium).monospacedDigit())
                    .frame(width: 44, height: 22)
                    .glassEffect(.regular, in: .capsule)
            }
            .buttonStyle(.glass)
        }
    }

    private func button(_ symbol: String, _ help: String, _ action: @escaping () -> Void) -> some View {
        Button { withAnimation(.smooth(duration: 0.25)) { action() } } label: {
            Image(systemName: symbol).frame(width: 30, height: 30)
        }
        .help(help)
    }
}
