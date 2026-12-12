import AppKit
import SceneKit
import SwiftUI

/// The planet map on a 3D globe (Phase 10c). The mesh is built here, on the planet's true
/// spheroid, with each vertex's texture coordinate taken from the map's own convention
/// (planetographic latitude, longitude increasing left or right), so nothing depends on
/// SceneKit's sphere mapping. Body axes are derotation's: x to longitude 0, z to the north pole;
/// in the scene the north pole is +y.
struct GlobeInfo: Decodable, Sendable {
    let map: String; let texture: String; let planet: String; let system: String
    let lonIncreasing: String; let latTop: Double; let eastPositive: Bool; let flattening: Double
    let de: Double; let cm: Double; let polePa: Double; let cmRate: Double
    let rings: RingInfo?
}

/// Saturn's ring map for the 3D view (Phase 10d): texture with ring longitude theta across
/// (-180..180, 0 = toward the viewer that night, prograde) and radius down (rMin..rMax, Saturn
/// equatorial radii), opacity in alpha. Radii of the ring edges and the view's extent.
struct RingInfo: Decodable, Sendable {
    let texture: String; let rMin: Double; let rMax: Double
    let inner: Double; let outer: Double; let extent: Double
}

@MainActor @Observable
final class GlobeModel {
    private(set) var info: GlobeInfo?
    var cm = 0.0 { didSet { apply() } }
    var lat = 0.0 { didSet { apply() } }
    var lit = true { didSet { material?.lightingModel = lit ? .lambert : .constant } }
    var spinning = false { didSet { spinning ? startSpin() : stopSpin() } }
    /// Saturn's rings on the globe (only when the map has a ring map).
    var showRings = true { didSet { applyRings() } }
    var hasRings: Bool { info?.rings != nil && ringNode.geometry != nil }
    /// Preview zoom (1 = fitted: the planet, or its rings, with a margin). Exports never use it:
    /// the Python globe job frames the picture itself.
    private(set) var zoom: Double = 1
    /// Where the view is centred, in scene units across / up the screen (pan after zooming in).
    private(set) var pan: CGPoint = .zero
    static let minZoom = 0.8
    static let maxZoom = 8.0
    var canZoomIn: Bool { zoom < Self.maxZoom * (1 - 1e-9) }
    var canZoomOut: Bool { zoom > Self.minZoom * (1 + 1e-9) }
    /// Half the view's height in scene units when fitted (planet radius 1).
    var fittedScale: Double { 1.12 * (showRings && hasRings ? (info?.rings?.extent ?? 1) : 1) }

    let scene = SCNScene()
    let cameraNode = SCNNode()
    private let globe = SCNNode()
    /// Turned with the globe: ring longitude 0 (the near side when the ring map was made) stays
    /// at the night's central meridian, so dragging or spinning turns the rings too.
    private let ringNode = SCNNode()
    private var material: SCNMaterial?
    private var spinTask: Task<Void, Never>?

    init() {
        let cam = SCNCamera()
        cam.usesOrthographicProjection = true
        cam.orthographicScale = 1.12
        cam.zNear = 0.1; cam.zFar = 20
        cameraNode.camera = cam
        let light = SCNNode()
        light.light = SCNLight()
        light.light?.type = .directional
        light.light?.intensity = 1000
        cameraNode.addChildNode(light)   // a headlight: lit from the viewer, like a full-phase planet
        let ambient = SCNNode()
        ambient.light = SCNLight()
        ambient.light?.type = .ambient
        ambient.light?.intensity = 0   // headlight only: SceneKit lights in linear light, so its limb is already softer than the map's
        scene.rootNode.addChildNode(ambient)
        scene.rootNode.addChildNode(globe)
        ringNode.renderingOrder = 10   // after the opaque globe: blended over it, hidden behind it
        scene.rootNode.addChildNode(ringNode)
        scene.rootNode.addChildNode(cameraNode)
        scene.background.contents = NSColor.black
    }

    func load(_ i: GlobeInfo) {
        info = i
        guard let tex = NSImage(contentsOfFile: i.texture) else { return }
        let geo = Self.spheroid(info: i)
        let mat = SCNMaterial()
        mat.diffuse.contents = tex
        mat.diffuse.wrapS = .repeat
        mat.diffuse.wrapT = .clamp
        mat.diffuse.mipFilter = .linear
        mat.lightingModel = lit ? .lambert : .constant
        mat.isDoubleSided = false
        geo.materials = [mat]
        material = mat
        globe.geometry = geo
        ringNode.geometry = i.rings.flatMap { Self.ringGeometry($0) }
        applyRings()
        cm = i.cm
        lat = i.de
        apply()
    }

    /// Back to the night's view: its mid-time central meridian and tilt.
    func resetToNight() { if let i = info { spinning = false; cm = i.cm; lat = i.de } }

    /// Zoom by `factor`, keeping the point under `at` (view points from the top-left of a view
    /// of `size`) in place; nil = the view's centre. Stops at the limits without moving the view.
    func zoom(by factor: Double, at point: CGPoint? = nil, in size: CGSize = .zero) {
        let z = min(max(zoom * factor, Self.minZoom), Self.maxZoom)
        if abs(z - zoom) < 1e-12 { return }
        if let p = point, size.height > 0 {
            let u = 2 * fittedScale / zoom / Double(size.height), u2 = 2 * fittedScale / z / Double(size.height)
            let dx = (Double(p.x) - Double(size.width) / 2), dy = (Double(size.height) / 2 - Double(p.y))
            pan = CGPoint(x: Double(pan.x) + dx * (u - u2), y: Double(pan.y) + dy * (u - u2))
        }
        zoom = z
        clampPan()
        applyScale()
        apply()
    }

    /// ⌘0: back to the fitted view (zoom 1, centred). The turn is kept.
    func resetZoom() { zoom = 1; pan = .zero; applyScale(); apply() }

    /// ⌥-drag / right-drag: move the view (view points), when zoomed in.
    func panBy(dx: Double, dy: Double, viewHeight: Double) {
        guard viewHeight > 0 else { return }
        let u = 2 * fittedScale / zoom / viewHeight
        pan = CGPoint(x: Double(pan.x) - dx * u, y: Double(pan.y) + dy * u)
        clampPan()
        apply()
    }

    /// Keep the centre of the view on the planet (or its rings).
    private func clampPan() {
        let r = max(0, fittedScale / 1.12 * (1 - 1 / zoom))
        if zoom <= 1 { pan = .zero; return }
        pan = CGPoint(x: min(r, max(-r, Double(pan.x))), y: min(r, max(-r, Double(pan.y))))
    }

    private func applyScale() { cameraNode.camera?.orthographicScale = fittedScale / zoom }

    /// Drag: the surface follows the pointer (right = features move right; down = tip north toward you).
    func drag(dx: Double, dy: Double) {
        guard let i = info else { return }
        let dLonE = -dx * 0.35
        cm = (cm + (i.eastPositive ? dLonE : -dLonE)).truncatingRemainder(dividingBy: 360)
        if cm < 0 { cm += 360 }
        lat = min(90, max(-90, lat + dy * 0.35))
    }

    private func apply() {
        guard let i = info else { return }
        // turn the body so that the central meridian faces the camera (+z), see the design note
        let lonE = i.eastPositive ? cm : -cm
        globe.eulerAngles = SCNVector3(0, CGFloat((-90 - lonE) * .pi / 180), 0)
        let lonNight = i.eastPositive ? i.cm : -i.cm
        ringNode.eulerAngles = SCNVector3(0, CGFloat((lonNight - lonE) * .pi / 180), 0)
        let la = lat * .pi / 180
        cameraNode.position = SCNVector3(0, CGFloat(5 * sin(la)), CGFloat(5 * cos(la)))
        cameraNode.look(at: SCNVector3(0, 0, 0), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        if pan != .zero {   // move across the screen: the camera's own right and up axes
            let r = cameraNode.worldRight, u = cameraNode.worldUp, c = cameraNode.position
            let px = pan.x, py = pan.y
            cameraNode.position = SCNVector3(c.x + r.x * px + u.x * py, c.y + r.y * px + u.y * py, c.z + r.z * px + u.z * py)
        }
    }

    private func applyRings() {
        let on = showRings && hasRings
        ringNode.isHidden = !on
        clampPan()
        applyScale()   // the zoom is kept: relative to the fitted view with or without rings
        apply()
    }

    /// Flat annulus in the ring plane (scene xz): a point at ring longitude theta and radius r is
    /// at (r sin theta, 0, r cos theta), theta = 0 toward the camera in the night's view,
    /// prograde = counter-clockwise seen from the north (+y).
    static func ringGeometry(_ r: RingInfo, nTheta: Int = 360, nR: Int = 24) -> SCNGeometry? {
        guard let tex = NSImage(contentsOfFile: r.texture) else { return nil }
        var verts: [SCNVector3] = [], norms: [SCNVector3] = [], uvs: [CGPoint] = []
        for j in 0...nR {
            let v = Double(j) / Double(nR)
            let rad = r.rMin + v * (r.rMax - r.rMin)
            for c in 0...nTheta {
                let th = -180 + 360 * Double(c) / Double(nTheta)
                let t = th * .pi / 180
                verts.append(SCNVector3(CGFloat(rad * sin(t)), 0, CGFloat(rad * cos(t))))
                norms.append(SCNVector3(0, 1, 0))
                uvs.append(CGPoint(x: (th + 180) / 360, y: v))
            }
        }
        var idx: [UInt32] = []
        let w = UInt32(nTheta + 1)
        for j in 0..<UInt32(nR) {
            for c in 0..<UInt32(nTheta) {
                let a = j * w + c, b = a + 1, d = a + w, e = d + 1
                idx += [a, b, d, b, e, d]
            }
        }
        let geo = SCNGeometry(
            sources: [SCNGeometrySource(vertices: verts), SCNGeometrySource(normals: norms), SCNGeometrySource(textureCoordinates: uvs)],
            elements: [SCNGeometryElement(indices: idx, primitiveType: .triangles)])
        let mat = SCNMaterial()
        mat.diffuse.contents = tex
        mat.diffuse.wrapS = .repeat
        mat.diffuse.wrapT = .clamp
        mat.diffuse.mipFilter = .linear
        mat.lightingModel = .constant
        mat.isDoubleSided = true
        mat.blendMode = .alpha
        mat.transparencyMode = .aOne
        mat.writesToDepthBuffer = false
        geo.materials = [mat]
        return geo
    }

    private func startSpin() {
        spinTask?.cancel()
        spinTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(33))
                guard let self, let i = self.info else { return }
                self.cm = (self.cm + 0.6 * i.cmRate + 360).truncatingRemainder(dividingBy: 360)
            }
        }
    }

    private func stopSpin() { spinTask?.cancel(); spinTask = nil }

    /// Vertices on the spheroid x^2 + y^2 + (z/k)^2 = 1 at planetocentric latitudes; texture from
    /// the map at planetographic latitude tan(lat_g) = tan(lat_c) / k^2.
    static func spheroid(info i: GlobeInfo, nLon: Int = 180, nLat: Int = 90) -> SCNGeometry {
        let k = 1 - i.flattening
        var verts: [SCNVector3] = [], norms: [SCNVector3] = [], uvs: [CGPoint] = []
        verts.reserveCapacity((nLon + 1) * (nLat + 1))
        for r in 0...nLat {
            let latC = (90 - 180 * Double(r) / Double(nLat)) * .pi / 180
            let rad = 1 / (cos(latC) * cos(latC) + pow(sin(latC) / k, 2)).squareRoot()
            let latG = atan(tan(latC) / (k * k)) * 180 / .pi
            let v = min(1, max(0, (i.latTop - latG) / (2 * i.latTop)))
            for c in 0...nLon {
                let lon = 360 * Double(c) / Double(nLon)          // system longitude
                let lonE = (i.eastPositive ? lon : -lon) * .pi / 180
                let bx = rad * cos(latC) * cos(lonE), by = rad * cos(latC) * sin(lonE), bz = rad * sin(latC)
                verts.append(SCNVector3(CGFloat(bx), CGFloat(bz), CGFloat(-by)))
                var nx = bx, ny = by, nz = bz / (k * k)
                let nl = (nx * nx + ny * ny + nz * nz).squareRoot()
                nx /= nl; ny /= nl; nz /= nl
                norms.append(SCNVector3(CGFloat(nx), CGFloat(nz), CGFloat(-ny)))
                let u = i.lonIncreasing == "left" ? (360 - lon) / 360 : lon / 360
                uvs.append(CGPoint(x: u, y: v))
            }
        }
        var idx: [UInt32] = []
        idx.reserveCapacity(nLon * nLat * 6)
        let w = UInt32(nLon + 1)
        for r in 0..<UInt32(nLat) {
            for c in 0..<UInt32(nLon) {
                let a = r * w + c, b = a + 1, d = a + w, e = d + 1
                // counter-clockwise seen from outside: with west-positive longitudes the next column
                // (b) lies to the west, i.e. left of a on the screen (north up, east right)
                if i.eastPositive { idx += [a, d, b, b, d, e] } else { idx += [a, b, d, b, e, d] }
            }
        }
        let geo = SCNGeometry(
            sources: [SCNGeometrySource(vertices: verts), SCNGeometrySource(normals: norms), SCNGeometrySource(textureCoordinates: uvs)],
            elements: [SCNGeometryElement(indices: idx, primitiveType: .triangles)])
        return geo
    }
}

/// The 3D stage: drag to turn, readout of the facing longitude and tilt, Spin / Lit / Reset.
struct GlobeStage: View {
    let model: GlobeModel

    var body: some View {
        SceneView(scene: model.scene, pointOfView: model.cameraNode, options: [.rendersContinuously])
            .overlay { GlobeInput(model: model) }
            .overlay(alignment: .topTrailing) { GlobeZoomControls(model: model).padding(14) }
            .overlay(alignment: .bottomLeading) {
                if let i = model.info {
                    HStack(spacing: 14) {
                        Text("CM \(i.system) \(model.cm.formatted(.number.precision(.fractionLength(1))))°")
                        Text("latitude \(model.lat.formatted(.number.precision(.fractionLength(1))))°")
                    }
                    .font(Theme.brand(12, .medium).monospacedDigit())
                    .padding(.horizontal, 12).padding(.vertical, 6)
                    .glassEffect(.regular, in: .capsule)
                    .padding(14)
                }
            }
            .overlay(alignment: .bottomTrailing) {
                @Bindable var m = model
                HStack(spacing: 10) {
                    Toggle(isOn: $m.spinning) { Label("Spin", systemImage: "arrow.trianglehead.2.clockwise.rotate.90") }
                        .help("Turn the globe the way the planet turns")
                    Toggle(isOn: $m.lit) { Label("Lit", systemImage: "sun.max") }
                        .help("Light from the viewer (darker toward the limb), or the map's flat brightness")
                    if model.hasRings {
                        Toggle(isOn: $m.showRings) { Label("Rings", systemImage: "circle.circle") }
                            .help("Saturn's rings from the ring map (made with the map from the same stacks; unseen parts filled from the ring profile)")
                            .accessibilityIdentifier("globe.rings")
                    }
                    Button { model.resetToNight() } label: { Label("Night's view", systemImage: "scope") }
                        .help("Back to the night's mid-time central meridian and tilt")
                }
                .toggleStyle(.button)
                .padding(10)
                .glassEffect(.regular, in: .capsule)
                .padding(14)
            }
            .help("Drag to turn the globe; scroll or pinch to zoom, ⌥-drag to move. Grey: surface not seen that night.")
    }
}

/// Glass zoom buttons of the globe (same look as the image stages'). Preview only.
struct GlobeZoomControls: View {
    let model: GlobeModel

    var body: some View {
        GlassEffectContainer(spacing: 6) {
            VStack(spacing: 6) {
                ZoomButton(symbol: "plus.magnifyingglass",
                           help: model.canZoomIn ? "Zoom in (⌘+). Preview only: exports keep their own framing"
                                                 : "Zoomed in as far as it goes (\(Int(GlobeModel.maxZoom))×)",
                           enabled: model.canZoomIn) { model.zoom(by: 1.25) }
                ZoomButton(symbol: "minus.magnifyingglass",
                           help: model.canZoomOut ? "Zoom out (⌘−). Preview only: exports keep their own framing"
                                                  : "Zoomed out as far as it goes",
                           enabled: model.canZoomOut) { model.zoom(by: 0.8) }
                Button { model.resetZoom() } label: {
                    Text(model.zoom.formatted(.number.precision(.fractionLength(model.zoom < 10 ? 1 : 0))) + "×")
                        .font(Theme.brand(11, .semibold).monospacedDigit())
                        .lineLimit(1).minimumScaleFactor(0.6)
                        .frame(width: 30, height: 30)
                }
                .help("Zoom \(model.zoom.formatted(.number.precision(.fractionLength(1))))×. Click for the whole planet (⌘0)")
            }
            .buttonStyle(.glass).tint(nil)
        }
    }
}

/// Transparent AppKit view over the globe: drag turns it, ⌥/right/middle-drag moves the view,
/// wheel and pinch zoom at the pointer, ⌘+ / ⌘− / ⌘0 zoom and reset.
private struct GlobeInput: NSViewRepresentable {
    let model: GlobeModel

    func makeNSView(context: Context) -> InputView { InputView() }
    func updateNSView(_ v: InputView, context: Context) { v.model = model }

    final class InputView: NSView {
        var model: GlobeModel?
        private var last: CGPoint?
        private var panning = false

        override var isFlipped: Bool { true }
        override var acceptsFirstResponder: Bool { true }
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            DispatchQueue.main.async { [weak self] in self?.window?.makeFirstResponder(self) }
        }

        private func loc(_ e: NSEvent) -> CGPoint { convert(e.locationInWindow, from: nil) }

        override func mouseDown(with e: NSEvent) {
            window?.makeFirstResponder(self)
            last = loc(e)
            panning = e.modifierFlags.contains(.option)
        }

        override func mouseDragged(with e: NSEvent) {
            guard let l = last else { return }
            let p = loc(e)
            last = p
            if panning { model?.panBy(dx: p.x - l.x, dy: p.y - l.y, viewHeight: bounds.height) }
            else { model?.drag(dx: p.x - l.x, dy: p.y - l.y) }
        }

        override func mouseUp(with e: NSEvent) { last = nil; panning = false }
        override func rightMouseDown(with e: NSEvent) { last = loc(e) }
        override func rightMouseDragged(with e: NSEvent) { panDrag(e) }
        override func otherMouseDown(with e: NSEvent) { last = loc(e) }
        override func otherMouseDragged(with e: NSEvent) { panDrag(e) }

        private func panDrag(_ e: NSEvent) {
            guard let l = last else { return }
            let p = loc(e)
            model?.panBy(dx: p.x - l.x, dy: p.y - l.y, viewHeight: bounds.height)
            last = p
        }

        override func scrollWheel(with e: NSEvent) {
            guard let model else { return }
            if e.hasPreciseScrollingDeltas && !e.modifierFlags.contains(.command) {
                // trackpad two-finger scroll moves the zoomed-in view, like the image stages (pinch zooms)
                model.panBy(dx: e.scrollingDeltaX, dy: e.scrollingDeltaY, viewHeight: bounds.height)
            } else {
                let d = e.hasPreciseScrollingDeltas ? e.scrollingDeltaY / 50 : e.scrollingDeltaY / 4
                if d != 0 { model.zoom(by: pow(1.25, d), at: loc(e), in: bounds.size) }
            }
        }

        override func magnify(with e: NSEvent) {
            model?.zoom(by: 1 + e.magnification, at: loc(e), in: bounds.size)
        }

        override func keyDown(with e: NSEvent) {
            if e.modifierFlags.contains(.command) {
                switch e.charactersIgnoringModifiers {
                case "0": model?.resetZoom(); return
                case "=", "+": model?.zoom(by: 1.25); return
                case "-": model?.zoom(by: 0.8); return
                default: break
                }
                if e.modifierFlags.contains(.shift), e.keyCode == 29 { model?.resetZoom(); return }
            }
            super.keyDown(with: e)
        }
    }
}
