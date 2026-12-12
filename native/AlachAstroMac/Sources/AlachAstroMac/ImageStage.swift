import AppKit
import SwiftUI

/// The zoom the user chose, shared by every stage (all tabs, panels and images): the scale and
/// which part of the planet is in the middle of the view (offset from the planet's centre, in
/// image pixels). The app starts at 100 % (1 image pixel per point); nil scale = fit each image
/// (after Fit planet, until the next zoom).
@MainActor enum SharedZoom {
    static var scale: CGFloat? = 1
    static var delta: CGPoint = .zero
}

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
            if let r = pendingShow { pendingShow = nil; show(r) }
            else if let r = pendingFit { pendingFit = nil; fit(r) }
            else if oldValue.width > 0 {
                offset.x += (viewSize.width - oldValue.width) / 2
                offset.y += (viewSize.height - oldValue.height) / 2
            }
        }
    }
    private var pendingFit: CGRect??
    private var pendingShow: CGRect?
    /// The planet's centre in the current image (image px): what the shared zoom is relative to.
    private(set) var anchor: CGPoint?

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
        anchor = CGPoint(x: r.midX, y: r.midY)
        scale = min(viewSize.width / r.width, viewSize.height / r.height) * margin
        offset = CGPoint(x: viewSize.width / 2 - (r.midX + 0.5) * scale,
                         y: viewSize.height / 2 - (r.midY + 0.5) * scale)
    }

    /// Zoom keeping the image point under `at` (view coordinates) fixed. A user action: the
    /// new zoom becomes the shared one.
    /// Zoom-in limit: 1600 % (a small stack shows its pixels as 16-point blocks), or 2x the
    /// whole image's fit when a tiny image in a large view fits beyond that.
    var maxScale: CGFloat { max(Self.maxZoom, fitScale.map { $0 * 2 } ?? 0) }
    /// Zoom-out limit: the smaller of half the whole image's fit and 25 %, so the image never
    /// shrinks to a dot yet can always be seen whole with room around it.
    var minScale: CGFloat { min(Self.minZoom, fitScale.map { $0 / 2 } ?? Self.minZoom) }
    static let maxZoom: CGFloat = 16
    static let minZoom: CGFloat = 0.25
    /// Scale that fits the whole image (as `fit()` with its margin), nil before the first layout.
    private var fitScale: CGFloat? {
        guard viewSize.width > 0, imageSize.width > 0 else { return nil }
        return min(viewSize.width / imageSize.width, viewSize.height / imageSize.height) * 0.92
    }
    var canZoomIn: Bool { scale < maxScale * (1 - 1e-6) }
    var canZoomOut: Bool { scale > minScale * (1 + 1e-6) }

    func zoom(by factor: CGFloat, at point: CGPoint? = nil) {
        let a = point ?? CGPoint(x: viewSize.width / 2, y: viewSize.height / 2)
        let p = toImage(a)
        let lo = minScale, hi = maxScale
        let target = min(max(scale * factor, lo), hi)
        // at a limit already (wheel / pinch keep pushing): change nothing, so no pan drift
        if abs(target - scale) < 1e-9 * max(1, scale) { return }
        scale = target
        offset = CGPoint(x: a.x - (p.x + 0.5) * scale, y: a.y - (p.y + 0.5) * scale)
        remember()
    }

    /// Show a new image: with a shared zoom, at that zoom and the same place on the planet
    /// (`rect` = the planet in image px); otherwise fit the planet.
    func show(_ rect: CGRect?) {
        guard let s = SharedZoom.scale, let r = rect else { fit(rect); return }
        guard viewSize.width > 0 else { pendingShow = r; return }
        anchor = CGPoint(x: r.midX, y: r.midY)
        scale = s
        centre(on: CGPoint(x: r.midX + SharedZoom.delta.x, y: r.midY + SharedZoom.delta.y))
    }

    /// Fit planet (button, ⇧⌘0, double-click): back to fitting every image.
    func fitPlanet(_ rect: CGRect?) {
        SharedZoom.scale = nil
        SharedZoom.delta = .zero
        fit(rect)
    }

    /// A stage appears (tab switch): take over the zoom chosen elsewhere meanwhile.
    func syncZoom() {
        guard let s = SharedZoom.scale, let a = anchor, viewSize.width > 0 else { return }
        let target = CGPoint(x: a.x + SharedZoom.delta.x, y: a.y + SharedZoom.delta.y)
        let here = toImage(CGPoint(x: viewSize.width / 2, y: viewSize.height / 2))
        if abs(scale - s) < 1e-6, hypot(here.x - target.x, here.y - target.y) < 0.5 { return }
        scale = s
        centre(on: target)
    }

    private func centre(on p: CGPoint) {
        offset = CGPoint(x: viewSize.width / 2 - (p.x + 0.5) * scale,
                         y: viewSize.height / 2 - (p.y + 0.5) * scale)
    }

    /// Store this camera's zoom and view centre (relative to the planet) as the shared zoom.
    private func remember() {
        SharedZoom.scale = scale
        if let a = anchor, viewSize.width > 0 {
            let c = toImage(CGPoint(x: viewSize.width / 2, y: viewSize.height / 2))
            SharedZoom.delta = CGPoint(x: c.x - a.x, y: c.y - a.y)
        }
    }

    /// 100 %: 1 image pixel = 1 point, the macOS "Actual Size" convention (Preview, Finder).
    /// On a Retina screen that is 2×2 screen pixels per image pixel.
    func actualSize() { zoom(by: 1 / scale) }

    /// A user pan: with a shared zoom, the new place on the planet is shared too.
    func pan(_ d: CGSize) {
        offset.x += d.width; offset.y += d.height
        if SharedZoom.scale != nil { remember() }
    }

    /// A Sendable snapshot of the mapping, for Canvas renderers.
    var xform: StageXform { StageXform(scale: scale, offset: offset) }

    /// Screen pixels per point of the stage's window (set by the stage view).
    var backing: CGFloat = 2
    /// Zoom in percent of actual size (points per image pixel).
    var percent: Int { Int((scale * 100).rounded()) }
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
    var keyUp: ((NSEvent) -> Bool)?           // key released (hold-to-show)
}

/// An image with overlay layers drawn on top, plus zoom/pan and editing input.
/// Wheel = zoom (mouse) / pan (trackpad), pinch = zoom, ⌥-drag / right- or middle-drag = pan,
/// double-click = fit. ⇧⌘0 fit and ⌘0 100 % are handled here too.
struct ImageStage<Overlay: View>: View {
    let image: NSImage?
    let pixelSize: CGSize
    let camera: StageCamera
    var fitRect: CGRect?
    var handlers = StageHandlers()
    /// False for a second stage sharing a camera (side by side): only one stage sets the
    /// camera's view size, else panes a pixel apart resize each other without end.
    var drivesCamera = true
    /// Smooth scaling at every zoom (a rendered picture, not pixels to inspect).
    var smooth = false
    @ViewBuilder var overlay: (StageCamera) -> Overlay

    var body: some View {
        ZStack {
                Theme.plate
                let t = camera.xform
                let size = pixelSize
                if let image {
                    let img = Image(nsImage: image).interpolation(t.scale >= 1 && !smooth ? .none : .high)
                    Canvas { ctx, _ in
                        let r = CGRect(origin: t.offset,
                                       size: CGSize(width: size.width * t.scale, height: size.height * t.scale))
                        ctx.draw(img, in: r)
                    }
                }
                overlay(camera).allowsHitTesting(false)
                StageInput(camera: camera, fitRect: fitRect, handlers: handlers, drivesCamera: drivesCamera)
        }
        .clipped()
        .onAppear { camera.syncZoom() }
    }
}

/// Transparent AppKit view that collects mouse, scroll, pinch and key events.
private struct StageInput: NSViewRepresentable {
    let camera: StageCamera
    let fitRect: CGRect?
    let handlers: StageHandlers
    var drivesCamera = true

    func makeNSView(context: Context) -> InputView { InputView() }

    func updateNSView(_ v: InputView, context: Context) {
        v.camera = camera
        v.drivesCamera = drivesCamera
        if drivesCamera, v.bounds.width > 0, camera.viewSize != v.bounds.size { camera.viewSize = v.bounds.size }
        v.fitRect = fitRect
        v.handlers = handlers
    }

    final class InputView: NSView {
        var camera: StageCamera?
        var fitRect: CGRect?
        var handlers = StageHandlers()
        var drivesCamera = true
        private var last: CGPoint?
        private var panning = false

        override var isFlipped: Bool { true }
        override var acceptsFirstResponder: Bool { true }
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

        override func setFrameSize(_ newSize: NSSize) {
            super.setFrameSize(newSize)
            if drivesCamera { camera?.viewSize = newSize }
            if let b = window?.backingScaleFactor { camera?.backing = b }
        }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            DispatchQueue.main.async { [weak self] in self?.window?.makeFirstResponder(self) }
        }

        private func loc(_ e: NSEvent) -> CGPoint { convert(e.locationInWindow, from: nil) }

        override func mouseDown(with e: NSEvent) {
            window?.makeFirstResponder(self)
            if e.clickCount == 2 { camera?.fitPlanet(fitRect); return }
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
                // ⇧⌘0 = Fit planet (⌘9 is the ninth tab); key code, since ⇧0 types ")" on most layouts
                if e.modifierFlags.contains(.shift), e.keyCode == 29 { camera?.fitPlanet(fitRect); return }
                switch e.charactersIgnoringModifiers {
                case "0": camera?.actualSize(); return
                case "=", "+": camera?.zoom(by: 1.25); return
                case "-": camera?.zoom(by: 0.8); return
                default: break
                }
            }
            if handlers.key?(e) == true { return }
            super.keyDown(with: e)
        }

        override func keyUp(with e: NSEvent) {
            if handlers.keyUp?(e) == true { return }
            super.keyUp(with: e)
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
                button("plus.magnifyingglass",
                       camera.canZoomIn ? "Zoom in (⌘+)" : "Zoomed in as far as it goes (\(Int((camera.maxScale * 100).rounded())) %)",
                       enabled: camera.canZoomIn) { camera.zoom(by: 1.25) }
                    .accessibilityIdentifier("zoom.in")
                button("minus.magnifyingglass",
                       camera.canZoomOut ? "Zoom out (⌘−)" : "Zoomed out as far as it goes (\(Int((camera.minScale * 100).rounded())) %)",
                       enabled: camera.canZoomOut) { camera.zoom(by: 0.8) }
                    .accessibilityIdentifier("zoom.out")
                button("scope", "Fit planet (⇧⌘0): fit every image again") { camera.fitPlanet(fitRect) }
                // the zoom level is the actual-size button's label: click for 100 %
                Button { withAnimation(.smooth(duration: 0.25)) { camera.actualSize() } } label: {
                    Text("\(camera.percent)%")
                        .font(Theme.brand(11, .semibold).monospacedDigit())
                        .lineLimit(1).minimumScaleFactor(0.6)
                        .frame(width: 30, height: 30)
                }
                .help("Zoom \(camera.percent) %. Click for actual size, 100 % (⌘0)")
            }
            .buttonStyle(.glass).tint(nil)   // neutral glass (no tint: never the accent)
        }
    }

    private func button(_ symbol: String, _ help: String, enabled: Bool = true,
                        _ action: @escaping () -> Void) -> some View {
        ZoomButton(symbol: symbol, help: help, enabled: enabled, action: action)
    }
}

/// One round glass zoom button (image stages and the globe). A disabled button keeps its
/// tooltip, which says why (the zoom limit).
struct ZoomButton: View {
    let symbol: String
    let help: String
    var enabled = true
    let action: () -> Void

    var body: some View {
        Button { withAnimation(.smooth(duration: 0.25)) { action() } } label: {
            Image(systemName: symbol).frame(width: 30, height: 30)
        }
        .disabled(!enabled)
        .help(help)
    }
}
