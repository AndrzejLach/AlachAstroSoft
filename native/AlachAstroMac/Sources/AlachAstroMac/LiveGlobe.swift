import AppKit
import SceneKit
import SwiftUI
import simd

/// The service's description of a moment's picture as a 3D body (core/simulate/live.py): what the
/// Ephemeris disc draws itself while the user zooms or drags the time, until the exact picture
/// for the new zoom or moment arrives. Picture frame: x right, y up, z toward the viewer, in
/// equatorial radii; body frame: the map system's axes (x to longitude 0, z the north pole).
struct LiveGlobe: Decodable, Sendable {
    let texture: String
    let lonIncreasing: String
    let latTop: Double
    let planet: String
    let system: String
    let time: String
    let eastPositive: Bool
    let flattening: Double
    let matrix: [[Double]]          // body -> picture
    let spinDegPerDay: Double       // M(t + dt) = M(t) Rz(spin dt)
    let sun: [Double]               // picture frame
    let lonShift: Double            // the map turned by this (a map from another date)
    let centerX: Double
    let centerY: Double
    let radiusPx: Double
    let rings: LiveRings?
    enum CodingKeys: String, CodingKey {
        case texture, planet, system, time, matrix, sun, rings
        case lonIncreasing = "lon_increasing", latTop = "lat_top", eastPositive = "east_positive"
        case flattening, spinDegPerDay = "spin_deg_per_day", lonShift = "lon_shift"
        case centerX = "center_x", centerY = "center_y", radiusPx = "radius_px"
    }
    var mirrored: Bool { simd_determinant(m) < 0 }
    /// The same moment seen mirrored left-right in a picture `width` px wide (self-test).
    func mirroredCopy(width: Int) -> LiveGlobe {
        var r = matrix
        if r.count == 3 { r[0] = r[0].map { -$0 } }
        return LiveGlobe(texture: texture, lonIncreasing: lonIncreasing, latTop: latTop, planet: planet, system: system,
                         time: time, eastPositive: eastPositive, flattening: flattening, matrix: r,
                         spinDegPerDay: spinDegPerDay, sun: sun.count == 3 ? [-sun[0], sun[1], sun[2]] : sun,
                         lonShift: lonShift, centerX: Double(width - 1) - centerX, centerY: centerY,
                         radiusPx: radiusPx, rings: rings)
    }
    var m: simd_double3x3 {
        // rows of the reply -> a column-major simd matrix
        let r = matrix
        guard r.count == 3, r.allSatisfy({ $0.count == 3 }) else { return matrix_identity_double3x3 }
        return simd_double3x3(rows: [SIMD3(r[0][0], r[0][1], r[0][2]), SIMD3(r[1][0], r[1][1], r[1][2]),
                                     SIMD3(r[2][0], r[2][1], r[2][2])])
    }
}

/// The moons and their shadows in the picture's pixels at 15-min steps (core/simulate/live.py).
struct MoonTrack: Decodable, Sendable {
    struct Moon: Decodable, Sendable {
        let name: String; let rPx: Double
        let x: [Double]; let y: [Double]; let hidden: [Bool]
        let shadowX: [Double?]; let shadowY: [Double?]
        enum CodingKeys: String, CodingKey {
            case name, x, y, hidden, rPx = "r_px", shadowX = "shadow_x", shadowY = "shadow_y"
        }
    }
    struct At: Hashable {
        let name: String; let x: Double; let y: Double; let r: Double; let hidden: Bool
        let shadow: CGPoint?
    }
    let startUnix: Double
    let stepS: Double
    let moons: [Moon]
    enum CodingKeys: String, CodingKey { case moons, startUnix = "start_unix", stepS = "step_s" }

    /// Every moon at a moment (linear between steps), or none outside the track.
    func at(_ date: Date) -> [At] {
        let i = (date.timeIntervalSince1970 - startUnix) / max(stepS, 1)
        let k = Int(i.rounded(.down)), f = i - Double(k)
        return moons.compactMap { m in
            guard k >= 0, k + 1 < m.x.count, k + 1 < m.y.count, k + 1 < m.hidden.count else { return nil }
            let near = f < 0.5 ? k : k + 1
            var sh: CGPoint?
            if let a = m.shadowX[k], let b = m.shadowY[k], let c = m.shadowX[k + 1], let d = m.shadowY[k + 1] {
                sh = CGPoint(x: a + (c - a) * f, y: b + (d - b) * f)
            } else if let a = m.shadowX[near], let b = m.shadowY[near] {
                sh = CGPoint(x: a, y: b)   // the shadow comes or goes within this step
            }
            return At(name: m.name, x: m.x[k] + (m.x[k + 1] - m.x[k]) * f, y: m.y[k] + (m.y[k + 1] - m.y[k]) * f,
                      r: m.rPx, hidden: m.hidden[near], shadow: sh)
        }
    }
}

struct LiveRings: Decodable, Sendable {
    let texture: String; let rMin: Double; let rMax: Double; let kind: String
    enum CodingKeys: String, CodingKey { case texture, kind, rMin = "r_min", rMax = "r_max" }
}

/// The scene: the body's frame (the reply's matrix), the surface turning in it (map shift + spin
/// since the picture's time), the rings in its equator, a directional Sun. A mirrored picture is
/// drawn unmirrored here and flipped by the view (a negative-determinant node turns its faces
/// inside out).
@MainActor
final class LiveGlobeModel {
    let scene = SCNScene()
    let cameraNode = SCNNode()
    private let body = SCNNode()       // picture frame <- scene frame of the globe mesh
    private let surface = SCNNode()    // turns about the pole
    private let ringNode = SCNNode()
    private let sunNode = SCNNode()
    private(set) var info: LiveGlobe?
    private var texturePath = ""
    private var ringPath = ""
    private(set) var ready = false
    /// Days from the picture's moment to the one shown.
    private(set) var offsetDays = 0.0

    init() {
        let cam = SCNCamera()
        cam.usesOrthographicProjection = true
        cam.orthographicScale = 1.2
        cam.zNear = 0.1; cam.zFar = 40
        cameraNode.camera = cam
        cameraNode.position = SCNVector3(0, 0, 10)
        sunNode.light = SCNLight()
        sunNode.light?.type = .directional
        sunNode.light?.intensity = 1000
        let ambient = SCNNode()
        ambient.light = SCNLight()
        ambient.light?.type = .ambient
        ambient.light?.intensity = 30   // the night side stays just visible against the sky
        scene.rootNode.addChildNode(ambient)
        scene.rootNode.addChildNode(sunNode)
        body.addChildNode(surface)
        ringNode.renderingOrder = 10   // after the opaque globe: blended over it, hidden behind it
        body.addChildNode(ringNode)
        scene.rootNode.addChildNode(body)
        scene.rootNode.addChildNode(cameraNode)
        scene.background.contents = NSColor.black
    }

    /// A new picture's globe: the mesh only when the map changed, the frame every time.
    func load(_ g: LiveGlobe?) {
        guard let g else { info = nil; ready = false; return }
        if g.texture != texturePath || surface.geometry == nil {
            guard let tex = NSImage(contentsOfFile: g.texture) else { info = nil; ready = false; return }
            let gi = GlobeInfo(map: "", texture: g.texture, planet: g.planet, system: g.system,
                               lonIncreasing: g.lonIncreasing, latTop: g.latTop, eastPositive: g.eastPositive,
                               flattening: g.flattening, de: 0, cm: 0, polePa: 0, cmRate: 1, rings: nil)
            let geo = GlobeModel.spheroid(info: gi)
            let mat = SCNMaterial()
            mat.diffuse.contents = tex
            mat.diffuse.wrapS = .repeat
            mat.diffuse.wrapT = .clamp
            mat.diffuse.mipFilter = .linear
            mat.lightingModel = .lambert
            geo.materials = [mat]
            surface.geometry = geo
            texturePath = g.texture
        }
        if let r = g.rings {
            if r.texture != ringPath {
                ringNode.geometry = GlobeModel.ringGeometry(
                    RingInfo(texture: r.texture, rMin: r.rMin, rMax: r.rMax, inner: 0, outer: 0, extent: 0))
                ringPath = r.texture
            }
        } else {
            ringNode.geometry = nil; ringPath = ""
        }
        info = g
        ready = true
        let flip = g.mirrored ? simd_double3x3(diagonal: SIMD3(-1, 1, 1)) : matrix_identity_double3x3
        let fm = flip * g.m
        // scene vertex = (bx, bz, -by): the node maps scene axes to picture axes
        let c0 = fm.columns.0, c1 = fm.columns.2, c2 = -fm.columns.1
        body.simdTransform = simd_float4x4(columns: (
            SIMD4(Float(c0.x), Float(c0.y), Float(c0.z), 0), SIMD4(Float(c1.x), Float(c1.y), Float(c1.z), 0),
            SIMD4(Float(c2.x), Float(c2.y), Float(c2.z), 0), SIMD4(0, 0, 0, 1)))
        // ring longitude 0 toward the viewer: body (0, -1, 0) turned to the observer's longitude
        let d = g.m.inverse * SIMD3(0, 0, 1)
        ringNode.eulerAngles = SCNVector3(0, CGFloat(atan2(d.y, d.x) + .pi / 2), 0)
        let s = flip * SIMD3(g.sun.count == 3 ? g.sun[0] : 0, g.sun.count == 3 ? g.sun[1] : 0, g.sun.count == 3 ? g.sun[2] : 1)
        sunNode.simdPosition = SIMD3(Float(s.x * 10), Float(s.y * 10), Float(s.z * 10))
        let up: SIMD3<Float> = abs(s.y) > 0.9 ? [1, 0, 0] : [0, 1, 0]
        sunNode.simdLook(at: .zero, up: up, localFront: [0, 0, -1])
        offsetDays = 0
        turn()
    }

    /// The moment shown, as days from the picture's moment: the surface turns with the planet.
    func show(offsetDays d: Double) {
        guard ready, abs(d - offsetDays) > 1e-9 else { return }
        offsetDays = d
        turn()
    }

    private func turn() {
        guard let g = info else { return }
        let shiftE = g.eastPositive ? g.lonShift : -g.lonShift   // map value at L - shift shown at L
        let deg = shiftE + g.spinDegPerDay * offsetDays
        surface.eulerAngles = SCNVector3(0, CGFloat(deg.truncatingRemainder(dividingBy: 360) * .pi / 180), 0)
    }

    /// Frame the camera so the globe lies where the picture's disc is drawn in a view of `size`
    /// points: the picture's top-left at `origin`, `k` points per picture pixel.
    func frame(size: CGSize, origin: CGPoint, k: CGFloat) {
        guard let g = info, size.height > 0, k > 0 else { return }
        let unit = g.radiusPx * Double(k)   // points per equatorial radius
        let pcx = Double(origin.x) + (g.centerX + 0.5) * Double(k)
        let pcy = Double(origin.y) + (g.centerY + 0.5) * Double(k)
        let x = (Double(size.width) / 2 - pcx) / unit, y = (pcy - Double(size.height) / 2) / unit
        cameraNode.position = SCNVector3(CGFloat(g.mirrored ? -x : x), CGFloat(y), 10)
        cameraNode.camera?.orthographicScale = Double(size.height) / 2 / unit
    }

    /// The globe as the picture would have it (`size` px square, frame of the reply): self-test.
    func snapshot(size: Int) -> NSImage? {
        guard let g = info else { return nil }
        let n = CGFloat(size)
        frame(size: CGSize(width: n, height: n), origin: .zero, k: n / CGFloat(max(size, 1)))
        let r = SCNRenderer(device: MTLCreateSystemDefaultDevice(), options: nil)
        r.scene = scene
        r.pointOfView = cameraNode
        let img = r.snapshot(atTime: 0, with: CGSize(width: n, height: n), antialiasingMode: .multisampling4X)
        guard g.mirrored, let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil),
              let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return img }
        ctx.translateBy(x: n, y: 0); ctx.scaleBy(x: -1, y: 1)
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: n, height: n))
        return ctx.makeImage().map { NSImage(cgImage: $0, size: NSSize(width: n, height: n)) }
    }
}

/// The SceneKit view of the live globe, framed like the picture it stands in for.
struct LiveGlobeView: NSViewRepresentable {
    let model: LiveGlobeModel
    let size: CGSize
    let origin: CGPoint
    let k: CGFloat

    func makeNSView(context: Context) -> SCNView {
        let v = SCNView(frame: .zero, options: nil)
        v.scene = model.scene
        v.pointOfView = model.cameraNode
        v.backgroundColor = .black
        v.antialiasingMode = .multisampling4X
        v.allowsCameraControl = false
        v.rendersContinuously = false
        return v
    }

    func updateNSView(_ v: SCNView, context: Context) {
        model.frame(size: size, origin: origin, k: k)
        v.setNeedsDisplay(v.bounds)
    }
}
