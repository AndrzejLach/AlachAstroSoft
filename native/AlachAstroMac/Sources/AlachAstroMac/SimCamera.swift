import Foundation

/// A camera without hardware: a banded planet (or a defocused star for Collimate) on the
/// owner's sensor, with seeing (jitter + varying blur), drift, shot/read noise, exposure, gain,
/// Bayer mosaic and a frame rate limited like USB. Used by the self-test and to practise.
/// The simulated cameras as a driver: always available, listed after the real ones.
struct SimDriver: CameraDriver {
    var vendor: CameraVendor { .simulator }
    func load() -> String? { nil }
    var sdkVersion: String { "" }
    func cameras() -> [CameraInfo] { [SimCamera(scene: .planet).info, SimCamera(scene: .donut).info] }
    func device(_ info: CameraInfo) -> CameraDevice { SimCamera(scene: info.id.hasSuffix("donut") ? .donut : .planet) }
}

final class SimCamera: CameraDevice, @unchecked Sendable {
    enum Scene: String, Sendable { case planet, donut }

    let info: CameraInfo
    let scene: Scene
    private let lock = NSLock()
    private var exposureUs = 20_000, gain = 300, offset = 1, bandwidth = 100
    private var w = 480, h = 480, x0 = 728, y0 = 308, raw16 = false
    private var running = false
    private var next = Date()
    private var frameNo = 0
    private var rng = SplitMix(seed: 7)
    // planet / star centre on the sensor and its drift (px per frame at 100 fps)
    private var cx = 968.0, cy = 548.0
    private let drift = (0.004, -0.002)
    /// Collimation offset of the shadow as a fraction of the radius (settable for tests).
    var donutOffset = (0.06, -0.03)
    /// Atmospheric dispersion and a hidden ADC (practice + self-test of the ADC helper); nil = none.
    private var adc: SimADC?
    /// Simulated focuser (focus helper practice + self-test): position in steps; best focus is hidden.
    private var focusPos = 0.0
    private var focusBest = 0.0
    /// Extra blur per step away from best focus (px).
    let focusBlurPerStep = 1.6

    init(scene: Scene = .planet) {
        self.scene = scene
        info = CameraInfo(id: "sim:\(scene.rawValue)", vendor: .simulator, model: "ASI462MC",
                          name: scene == .planet ? "Simulated ASI462MC (planet)" : "Simulated ASI462MC (star)",
                          maxWidth: 1936, maxHeight: 1096, bayer: "RGGB", pixelUm: 2.9, bitDepth: 12, bins: [1, 2],
                          usb3: true, raw16: true)
    }

    func open() throws -> [CamControl: ControlRange] {
        [.gain: .init(min: 0, max: 600, def: 300, writable: true),
         .exposure: .init(min: 32, max: 2_000_000_000, def: 20_000, writable: true),
         .offset: .init(min: 0, max: 255, def: 1, writable: true),
         .bandwidth: .init(min: 40, max: 100, def: 100, writable: true),
         .wbR: .init(min: 1, max: 99, def: 52, writable: true),
         .wbB: .init(min: 1, max: 99, def: 95, writable: true),
         .gamma: .init(min: 1, max: 100, def: 50, writable: true),
         .flip: .init(min: 0, max: 3, def: 0, writable: true),
         .highSpeed: .init(min: 0, max: 1, def: 0, writable: true),
         .temperature: .init(min: -500, max: 1000, def: 20, writable: false)]
    }

    func close() { lock.withLock { running = false } }

    /// Turns the atmosphere and a hidden ADC on (random from `seed`) or off (nil).
    func simulateADC(seed: UInt64?) { lock.withLock { adc = seed.map(SimADC.init(seed:)) } }
    /// Turns the simulated ADC body (positive = clockwise seen from behind the camera).
    func turnADC(degrees: Double) { lock.withLock { adc?.turn(degrees) } }
    /// Opens (+) or closes (-) the simulated prisms; 1 = fully open.
    func moveADCLever(_ delta: Double) { lock.withLock { if let l = adc?.lever { adc?.lever = min(max(l + delta, 0), 1) } } }
    /// Puts the hidden best focus `best` steps from the current position (nil = in focus, no focuser).
    func simulateFocuser(best: Double?) { lock.withLock { focusPos = 0; focusBest = best ?? 0 } }
    /// Moves the simulated focuser by `steps` (any sign, fractions allowed).
    func moveFocus(_ steps: Double) { lock.withLock { focusPos += steps } }
    var focusPosition: Double { lock.withLock { focusPos } }
    var focusBestPosition: Double { lock.withLock { focusBest } }
    /// Blue-minus-red left after the simulated ADC (sensor px), for the self-test.
    var adcResidual: (Double, Double)? { lock.withLock { adc?.residual } }
    var adcLever: Double? { lock.withLock { adc?.lever } }

    func setControl(_ c: CamControl, _ value: Int) throws {
        lock.withLock {
            switch c {
            case .exposure: exposureUs = max(32, value)
            case .gain: gain = value
            case .offset: offset = value
            case .bandwidth: bandwidth = value
            default: break
            }
        }
    }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        lock.withLock { w = width; h = height; self.raw16 = raw16 }
    }

    func setStart(x: Int, y: Int) throws { lock.withLock { x0 = x; y0 = y } }
    func startVideo() throws { lock.withLock { running = true; next = Date() } }
    func stopVideo() { lock.withLock { running = false } }
    func temperature() -> Double? { 21.5 }
    func droppedFrames() -> Int { 0 }

    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let (period, ok) = lock.withLock { () -> (Double, Bool) in
            // USB-limited like a 462 on USB 3: ~135 fps at 480 x 480 RAW8, scaled by area and bandwidth
            let usb = 135.0 * 480 * 480 / Double(w * h) / Double(raw16 ? 2 : 1) * Double(bandwidth) / 100
            return (max(Double(exposureUs) / 1e6, 1 / min(usb, 400)), running)
        }
        guard ok else { return false }
        let wait = next.timeIntervalSinceNow
        if wait > Double(waitMs) / 1000 { Thread.sleep(forTimeInterval: Double(waitMs) / 1000); return false }
        if wait > 0 { Thread.sleep(forTimeInterval: wait) }
        lock.withLock {
            next = max(next.addingTimeInterval(period), Date().addingTimeInterval(-period))
            frameNo += 1
            render(into: buffer, size: size)
        }
        return true
    }

    /// Scene value 0...1 per colour at sensor position (x, y) relative to the target's centre.
    private func sceneValue(_ dx: Double, _ dy: Double, _ blur: Double, _ ch: Int) -> Double {
        switch scene {
        case .planet:
            let R = 150.0, flat = 0.93
            let ny = dy / (R * flat), nx = dx / R
            let rr = nx * nx + ny * ny
            let edge = (1 - sqrt(rr)) * R / max(blur, 0.6)
            guard edge > -3 else { return 0 }
            let inside = 1 / (1 + exp(-edge * 1.7))
            let mu = sqrt(max(0, 1 - min(rr, 1)))
            let bands = 1 - 0.22 * pow(sin(ny * 7.5), 2) * max(0, 1 - 0.4 * blur / 3) - 0.1 * pow(sin(ny * 19 + 0.6), 2) * max(0, 1 - blur / 3.2)
            let tint = [1.0, 0.86, 0.62][ch]
            return 0.95 * inside * (0.35 + 0.65 * pow(mu, 0.45)) * bands * tint
        case .donut:
            let R = 70.0
            let r = sqrt(dx * dx + dy * dy)
            let sx = dx - donutOffset.0 * R, sy = dy - donutOffset.1 * R
            let rs = sqrt(sx * sx + sy * sy)
            let soft = 1.2 + blur
            let outer = 1 / (1 + exp((r - R) / soft))
            let hole = 1 / (1 + exp((0.36 * R - rs) / soft))
            return 0.85 * outer * hole * [1.0, 0.95, 0.85][ch]
        }
    }

    private func render(into buffer: UnsafeMutableRawPointer, size: Int) {
        cx += drift.0; cy += drift.1
        if abs(cx - 968) > 120 { cx = 968 }
        if abs(cy - 548) > 80 { cy = 548 }
        // seeing: jitter up to ~2 px and a blur that wanders between good and poor
        let t = Double(frameNo)
        let seeingBlur = 0.8 + 1.3 * (0.5 + 0.5 * sin(t / 90)) + 0.4 * rng.unit()
        let defocus = focusBlurPerStep * abs(focusPos - focusBest)
        let blur = (seeingBlur * seeingBlur + defocus * defocus).squareRoot()
        let jx = rng.gauss() * 0.9, jy = rng.gauss() * 0.9
        let scale = Double(exposureUs) / 20_000 * pow(10, Double(gain - 300) / 200) * 0.62
        let readNoise = 0.006 * pow(10, Double(gain - 300) / 400)
        let full = raw16 ? 65535.0 : 255.0
        let off = Double(offset) / 255 * 0.08
        let res = adc?.residual ?? (0, 0)
        let n = w * h
        guard size >= n * (raw16 ? 2 : 1) else { return }
        let p8 = buffer.assumingMemoryBound(to: UInt8.self)
        let p16 = buffer.assumingMemoryBound(to: UInt16.self)
        for y in 0..<h {
            let sy = Double(y0 + y)
            for x in 0..<w {
                let sx = Double(x0 + x)
                let ch = ((x0 + x) & 1) + ((y0 + y) & 1)   // RGGB: 0 R, 1 G, 2 B
                // dispersion: red at -res/2 and blue at +res/2 of where green is
                let k = ch == 0 ? -0.5 : ch == 2 ? 0.5 : 0
                var v = sceneValue(sx - cx - jx - k * res.0, sy - cy - jy - k * res.1, blur, ch) * scale
                v += off + readNoise * rng.gauss() + sqrt(max(v, 0) * 0.002) * rng.gauss()
                let q = min(max(v, 0), 1) * full
                if raw16 { p16[y * w + x] = UInt16(q) } else { p8[y * w + x] = UInt8(q) }
            }
        }
    }
}

/// The atmosphere's red-blue spread (toward the "zenith", px) and an ADC whose prisms correct up to
/// `strength` px along the body's angle. Turning clockwise moves that angle by `parity` x the turn.
struct SimADC: Sendable {
    var atmosphere: (Double, Double)
    var angle: Double            // radians, direction of the ADC's correction in the image
    var lever = 0.0              // 0 = prisms cancelling, 1 = fully open
    let strength: Double
    let parity: Double

    init(seed: UInt64) {
        var r = SplitMix(seed: seed)
        let a = r.unit() * 2 * .pi, m = 2.5 + 2.5 * r.unit()
        atmosphere = (m * cos(a), m * sin(a))
        angle = r.unit() * 2 * .pi
        strength = 9
        parity = r.unit() < 0.5 ? 1 : -1
    }
    mutating func turn(_ degrees: Double) { angle += parity * degrees * .pi / 180 }
    var residual: (Double, Double) {
        (atmosphere.0 - strength * lever * cos(angle), atmosphere.1 - strength * lever * sin(angle))
    }
}

/// Small fast generator (SplitMix64) with uniform and Gaussian samples.
struct SplitMix: Sendable {
    private var s: UInt64
    private var spare: Double?
    init(seed: UInt64) { s = seed }
    mutating func next() -> UInt64 {
        s &+= 0x9E37_79B9_7F4A_7C15
        var z = s
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
    mutating func unit() -> Double { Double(next() >> 11) / Double(1 << 53) }
    mutating func gauss() -> Double {
        if let g = spare { spare = nil; return g }
        let u = max(unit(), 1e-12), v = unit()
        let r = sqrt(-2 * log(u))
        spare = r * sin(2 * .pi * v)
        return r * cos(2 * .pi * v)
    }
}
