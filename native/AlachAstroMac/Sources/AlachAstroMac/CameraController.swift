import CoreGraphics
import Foundation

/// A CGImage handed between threads (immutable once made).
struct FrameImage: @unchecked Sendable {
    let image: CGImage
}

/// Where the planet (or star) sits in the frame, from a quick threshold centroid.
struct FrameTarget: Equatable, Sendable {
    let x: Double
    let y: Double
    let radius: Double
}

/// What the UI shows about the running camera, refreshed by the preview queue.
struct CaptureStats: Sendable {
    var fps = 0.0
    var frames = 0
    var dropped = 0
    var timeouts = 0
    var restarts = 0
    var temperature: Double?
    var width = 0
    var height = 0
    var raw16 = false
    /// 256 bins per colour (R, G, B by Bayer position; one entry for mono) of the raw data.
    var histogram: [[Int]] = []
    /// 99.9th percentile of the brightest channel, % of full scale.
    var peakPct = 0.0
    /// Pixels at full scale, % of the frame.
    var saturatedPct = 0.0
    var target: FrameTarget?
    /// Arrival time of the frame `target` was measured on (ROI follow ignores targets older than its last move).
    var targetTime: Date?
    /// Detail on the planet: Laplacian RMS / mean brightness inside its disc, x 100 (seeing indicator).
    var sharpness: Double?
    /// Band-pass detail on the planet for the focus helper: Laplacian (spacing 2) of a 3 x 3 box-smoothed image /
    /// mean brightness, x 100. Pixel noise mostly drops out, so defocus shows clearly.
    var focusDetail: Double?
    /// Half-flux diameter of a small target (a star, radius < 20 px), px; nil for a planet.
    var starHFD: Double?
    var error: String?
    /// The recording in progress, or the last one (finished = true).
    var recording: RecordingStats?
}

/// One frame copied out of the capture loop for preview / analysis.
struct RawFrame: Sendable {
    let data: Data
    let width: Int
    let height: Int
    let raw16: Bool
    let bayer: String?
    let time: Date
}

/// Owns one camera on a dedicated thread in video mode. The loop never waits on the UI: a frame
/// is copied for the preview only when the preview queue is idle, and analysis taps get at most
/// a few frames a second. Every SDK call (controls too) is made on the capture thread.
final class CameraController: @unchecked Sendable {
    let device: CameraDevice
    let ranges: [CamControl: ControlRange]
    private let lock = NSLock()
    private var applied: CameraSettings?
    private var pending: CameraSettings
    private var stopFlag = false
    private var thread: Thread?
    private let done = DispatchSemaphore(value: 0)
    private let previewQueue = DispatchQueue(label: "pl.alach.capture.preview", qos: .userInitiated)
    private var previewBusy = false
    private var lastPreview = Date.distantPast
    private var taps: [String: TapEntry] = [:]
    private var stats = CaptureStats()
    private var image: FrameImage?
    private var frameTimes: [Date] = []
    private var recorder: SerRecorder?
    private var recordMeta: [String: Any] = [:]
    private var lastRecording: RecordingStats?
    private var appliedFormat: (w: Int, h: Int, x: Int, y: Int, raw16: Bool)?
    /// Called (on a background queue) when a recording has been written.
    var onRecorded: (@Sendable (RecordingStats) -> Void)?
    /// Display: stretch the preview between the 0.5th and 99.95th percentile (data are never changed).
    var stretch = false
    typealias Tap = @Sendable (RawFrame) -> Void
    private struct TapEntry { var interval: Double; var last: Date; let fn: Tap }
    /// Frames for analysis (Collimate, ADC), called on the preview queue at most `interval` apart.
    /// Several consumers can tap one camera; nil removes the tap.
    func setTap(_ key: String, interval: Double, _ fn: Tap?) {
        lock.withLock {
            if let fn { taps[key] = TapEntry(interval: interval, last: .distantPast, fn: fn) } else { taps[key] = nil }
        }
    }
    var previewInterval = 1.0 / 30

    init(device: CameraDevice, settings: CameraSettings) throws {
        self.device = device
        ranges = try device.open()
        pending = settings
    }

    var settings: CameraSettings { lock.withLock { pending } }
    func update(_ s: CameraSettings) { lock.withLock { pending = s } }
    var snapshot: (CaptureStats, FrameImage?) {
        lock.withLock {
            var s = stats
            s.recording = recorder?.snapshot ?? lastRecording
            return (s, image)
        }
    }
    var isRecording: Bool { lock.withLock { recorder != nil } }

    /// Starts writing every frame to a SER file (the ROI and bit depth in use now).
    func startRecording(_ req: RecordingRequest, meta: [String: Any]) throws -> URL {
        try lock.withLock {
            guard recorder == nil else { throw CameraError(message: "Already recording") }
            guard let f = appliedFormat, thread != nil else { throw CameraError(message: "Start the preview first") }
            let r = try SerRecorder(request: req, width: f.w, height: f.h, raw16: f.raw16, bayer: device.info.bayer)
            var m = meta
            m["roi"] = ["x": f.x, "y": f.y, "width": f.w, "height": f.h]
            m["temperature_start_c"] = stats.temperature
            recordMeta = m
            recorder = r
            lastRecording = nil
            return r.url
        }
    }

    /// Stops the recording now (the file is finished in the background).
    func stopRecording() { finishRecording() }

    private func finishRecording(wait: Bool = false) {
        let (r, meta): (SerRecorder?, [String: Any]) = lock.withLock {
            let r = recorder
            recorder = nil
            var m = recordMeta
            m["temperature_end_c"] = stats.temperature
            m["camera_dropped_frames"] = stats.dropped
            return (r, m)
        }
        guard let r else { return }
        let box = MetaBox(meta)
        let work = { [self] in
            let s = r.finish(meta: box.value)
            lock.withLock { lastRecording = s }
            onRecorded?(s)
        }
        if wait { work() } else { DispatchQueue.global(qos: .userInitiated).async(execute: work) }
    }

    var isRunning: Bool { lock.withLock { thread != nil && !stopFlag } }

    func start() {
        lock.withLock {
            guard thread == nil else { return }
            stopFlag = false
            let t = Thread { [self] in loop() }
            t.name = "camera capture"
            t.qualityOfService = .userInteractive
            thread = t
            t.start()
        }
    }

    /// Stops video and closes the camera (it can be opened again with a new controller).
    func stop() {
        let running: Bool = lock.withLock {
            guard thread != nil else { return false }
            stopFlag = true
            return true
        }
        if running { done.wait() }
        finishRecording(wait: true)
        lock.withLock { thread = nil }
        device.close()
    }

    // MARK: capture thread

    private func apply(_ s: CameraSettings, restartingVideo videoOn: inout Bool) throws {
        let old = applied
        let info = device.info
        if old == nil || old!.width != s.width || old!.height != s.height || old!.bin != s.bin || old!.raw16 != s.raw16 {
            if videoOn { device.stopVideo(); videoOn = false }
            let r = s.roi(for: info)
            if isRecording { finishRecording() }   // a SER keeps one frame size
            try device.setFormat(width: r.w, height: r.h, bin: s.bin, raw16: s.raw16 && info.raw16)
            try device.setStart(x: r.x, y: r.y)
            lock.withLock { appliedFormat = (r.w, r.h, r.x, r.y, s.raw16 && info.raw16) }
        } else if old!.centerX != s.centerX || old!.centerY != s.centerY {
            let r = s.roi(for: info)
            try device.setStart(x: r.x, y: r.y)
            lock.withLock { appliedFormat?.x = r.x; appliedFormat?.y = r.y }
        }
        func set(_ c: CamControl, _ v: Int, _ was: Int?) throws {
            guard let range = ranges[c], range.writable, v != was else { return }
            try device.setControl(c, range.clamp(v))
        }
        try set(.exposure, s.exposureUs, old?.exposureUs)
        try set(.gain, s.gain, old?.gain)
        try set(.offset, s.offset, old?.offset)
        try set(.bandwidth, s.bandwidth, old?.bandwidth)
        try set(.highSpeed, s.highSpeed ? 1 : 0, old.map { $0.highSpeed ? 1 : 0 })
        try set(.flip, s.flip, old?.flip)
        try set(.wbR, s.wbR, old?.wbR)
        try set(.wbB, s.wbB, old?.wbB)
        try set(.gamma, s.gamma, old?.gamma)
        applied = s
    }

    private func loop() {
        defer { done.signal() }
        var videoOn = false
        var buffer = [UInt8]()
        var current = CameraSettings()
        var misses = 0
        var lastTemp = Date.distantPast
        defer { if videoOn { device.stopVideo() } }
        while true {
            let (want, stop) = lock.withLock { (pending, stopFlag) }
            if stop { return }
            do {
                if want != applied {
                    try apply(want, restartingVideo: &videoOn)
                    current = want
                }
                let roi = current.roi(for: device.info)
                let size = roi.w * roi.h * (current.raw16 && device.info.raw16 ? 2 : 1)
                if buffer.count != size { buffer = [UInt8](repeating: 0, count: size) }
                if !videoOn { try device.startVideo(); videoOn = true }
                let wait = max(500, current.exposureUs / 500 + 500)
                let got = try buffer.withUnsafeMutableBytes { try device.read(into: $0.baseAddress!, size: size, waitMs: wait) }
                let now = Date()
                if !got {
                    misses += 1
                    lock.withLock { stats.timeouts += 1 }
                    if misses >= 3 {   // the SDK sometimes stalls on macOS: restart video mode
                        device.stopVideo(); videoOn = false; misses = 0
                        let (restarts, frames) = lock.withLock { stats.restarts += 1; return (stats.restarts, stats.frames) }
                        if frames == 0 && restarts >= 3 {   // never one frame: someone else has the camera
                            throw CameraError(message: "\(device.info.name) sends no frames. Another program may be using it "
                                + "(ASICap, or AlachAstroSoft in another window): close it and start again.")
                        }
                    }
                    continue
                }
                misses = 0
                if now.timeIntervalSince(lastTemp) > 2 {
                    lastTemp = now
                    let t = device.temperature(), d = device.droppedFrames()
                    lock.withLock { stats.temperature = t; stats.dropped = d }
                }
                if let rec = lock.withLock({ recorder }) {
                    let mid = now.addingTimeInterval(-Double(current.exposureUs) / 2e6)
                    let more = buffer.withUnsafeBytes { rec.add($0.baseAddress!, time: mid) }
                    if !more { finishRecording() }
                }
                frameArrived(buffer, roi.w, roi.h, current.raw16 && device.info.raw16, now)
            } catch {
                lock.withLock { stats.error = error.localizedDescription; stopFlag = true }
                return
            }
        }
    }

    private func frameArrived(_ buf: [UInt8], _ w: Int, _ h: Int, _ raw16: Bool, _ now: Date) {
        let (wantPreview, due) = lock.withLock { () -> (Bool, [Tap]) in
            stats.frames += 1
            frameTimes.append(now)
            while let first = frameTimes.first, now.timeIntervalSince(first) > 1.0 { frameTimes.removeFirst() }
            if frameTimes.count > 1, let a = frameTimes.first {
                stats.fps = Double(frameTimes.count - 1) / max(now.timeIntervalSince(a), 1e-3)
            }
            let p = !previewBusy && now.timeIntervalSince(lastPreview) >= previewInterval
            if p { previewBusy = true; lastPreview = now }
            var due: [Tap] = []
            if p {
                for (k, t) in taps where now.timeIntervalSince(t.last) >= t.interval {
                    taps[k]?.last = now
                    due.append(t.fn)
                }
            }
            return (p, due)
        }
        guard wantPreview else { return }
        let frame = RawFrame(data: Data(buf), width: w, height: h, raw16: raw16, bayer: device.info.bayer, time: now)
        previewQueue.async { [self] in
            let (img, hist, peak, sat, target, sharp, hfd, fd) = render(frame)
            lock.withLock {
                image = img
                stats.histogram = hist; stats.peakPct = peak; stats.saturatedPct = sat; stats.target = target; stats.targetTime = frame.time
                stats.sharpness = sharp; stats.starHFD = hfd; stats.focusDetail = fd
                stats.width = w; stats.height = h; stats.raw16 = raw16
                previewBusy = false
            }
            for t in due { t(frame) }
        }
    }

    // MARK: preview queue

    /// Debayered (2 x 2 cells) 8-bit preview, raw histogram, peak, saturation and target centroid.
    private func render(_ f: RawFrame) -> (FrameImage?, [[Int]], Double, Double, FrameTarget?, Double?, Double?, Double?) {
        let w = f.width, h = f.height, n = w * h
        var lv = [UInt8](repeating: 0, count: n)
        f.data.withUnsafeBytes { src in
            if f.raw16 {
                let s = src.bindMemory(to: UInt16.self)
                for i in 0..<n { lv[i] = UInt8(s[i] >> 8) }
            } else {
                let s = src.bindMemory(to: UInt8.self)
                for i in 0..<n { lv[i] = s[i] }
            }
        }
        let colour = f.bayer != nil
        // channel of each Bayer position: index = (y & 1) * 2 + (x & 1)
        let order: [Int] = switch f.bayer {
        case "BGGR": [2, 1, 1, 0]
        case "GRBG": [1, 0, 2, 1]
        case "GBRG": [1, 2, 0, 1]
        default: [0, 1, 1, 2]
        }
        var hist = Array(repeating: [Int](repeating: 0, count: 256), count: colour ? 3 : 1)
        var sat = 0
        for y in 0..<h {
            let row = y * w, py = (y & 1) * 2
            for x in 0..<w {
                let v = Int(lv[row + x])
                hist[colour ? order[py + (x & 1)] : 0][v] += 1
                if v == 255 { sat += 1 }
            }
        }
        func pct(_ hh: [Int], _ q: Double) -> Int {
            let total = hh.reduce(0, +), limit = Int(Double(total) * q)
            var acc = 0
            for (i, c) in hh.enumerated() { acc += c; if acc >= limit { return i } }
            return 255
        }
        let peak = hist.map { pct($0, 0.999) }.max() ?? 0
        // display levels
        var lo = 0.0, hi = 255.0
        if stretch {
            let all = (0..<256).map { i in hist.reduce(0) { $0 + $1[i] } }
            lo = Double(pct(all, 0.005)); hi = max(lo + 8, Double(pct(all, 0.9995)))
        }
        let k = 255 / (hi - lo)
        var lut = [UInt8](repeating: 0, count: 256)
        for i in 0..<256 { lut[i] = UInt8(max(0, min(255, (Double(i) - lo) * k))) }
        var rgba = [UInt8](repeating: 255, count: n * 4)
        var sx = 0.0, sy = 0.0, sw = 0.0
        let thr = UInt8(max(12, peak / 4))
        // luminance per 2 x 2 cell (colour) or per pixel (mono), for the sharpness measure
        let cs = colour ? 2 : 1, cw = w / cs, ch = h / cs
        var cells = [Float](repeating: 0, count: cw * ch)
        if colour {
            for y in stride(from: 0, to: h - 1, by: 2) {
                for x in stride(from: 0, to: w - 1, by: 2) {
                    let a = y * w + x
                    let cell = [lv[a], lv[a + 1], lv[a + w], lv[a + w + 1]]
                    var c = [0, 0, 0], m = [0, 0, 0]
                    for j in 0..<4 { c[order[j]] += Int(cell[j]); m[order[j]] += 1 }
                    let r = lut[c[0] / max(m[0], 1)], g = lut[c[1] / max(m[1], 1)], b = lut[c[2] / max(m[2], 1)]
                    for (dy, dx) in [(0, 0), (0, 1), (1, 0), (1, 1)] {
                        let o = ((y + dy) * w + x + dx) * 4
                        rgba[o] = r; rgba[o + 1] = g; rgba[o + 2] = b
                    }
                    let l = UInt8((c[0] / max(m[0], 1) + c[1] / max(m[1], 1) + c[2] / max(m[2], 1)) / 3)
                    if y / 2 < ch, x / 2 < cw { cells[(y / 2) * cw + x / 2] = Float(l) }
                    if l >= thr { let wgt = Double(l); sx += wgt * Double(x + 1); sy += wgt * Double(y + 1); sw += wgt }
                }
            }
        } else {
            for i in 0..<n {
                cells[i] = Float(lv[i])
                let v = lut[Int(lv[i])], o = i * 4
                rgba[o] = v; rgba[o + 1] = v; rgba[o + 2] = v
                if lv[i] >= thr { let wgt = Double(lv[i]); sx += wgt * Double(i % w); sy += wgt * Double(i / w); sw += wgt }
            }
        }
        var target: FrameTarget?
        if sw > 0, peak >= 24 {
            // equivalent-area radius of the pixels above the threshold
            let count = colour ? Double(hist[1][Int(thr)...].reduce(0, +)) * 2 : Double(hist[0][Int(thr)...].reduce(0, +))
            let radius = sqrt(max(count, 1) / .pi)
            // a planet is a compact bright disc: not most of the frame (room light, flats, clouds)
            if radius < 0.42 * Double(min(w, h)) { target = FrameTarget(x: sx / sw - 0.5 * (colour ? 1 : 0), y: sy / sw - 0.5 * (colour ? 1 : 0),
                                 radius: radius) }
        }
        var sharp: Double?, focus: Double?
        if let t = target {   // Laplacian RMS over the disc / its mean level
            let r = t.radius / Double(cs) * 0.9
            let x0 = max(1, Int(t.x / Double(cs) - r)), x1 = min(cw - 2, Int(t.x / Double(cs) + r))
            let y0 = max(1, Int(t.y / Double(cs) - r)), y1 = min(ch - 2, Int(t.y / Double(cs) + r))
            let floor = Float(thr)
            var l2 = 0.0, sum = 0.0, n = 0
            if x1 > x0, y1 > y0 {
                for y in y0...y1 {
                    for x in x0...x1 {
                        let i = y * cw + x, c = cells[i]
                        guard c >= floor else { continue }
                        let lap = 4 * c - cells[i - 1] - cells[i + 1] - cells[i - cw] - cells[i + cw]
                        l2 += Double(lap * lap); sum += Double(c); n += 1
                    }
                }
            }
            if n > 50, sum > 0 { sharp = (l2 / Double(n)).squareRoot() / (sum / Double(n)) * 100 }
            focus = bandDetail(cells, cw: cw, x0: x0, x1: x1, y0: y0, y1: y1, floor: floor)
        }
        var hfd: Double?
        if let t = target, t.radius < 20 {   // a star: half-flux diameter (in sensor px)
            let bg = Float(pct(hist[colour ? 1 : 0], 0.5))
            hfd = halfFluxDiameter(cells, width: cw, height: ch, cx: t.x / Double(cs), cy: t.y / Double(cs),
                                   radius: max(8, 4 * t.radius / Double(cs)), background: bg).map { $0 * Double(cs) }
        }
        let img = rgba.withUnsafeMutableBytes { p -> CGImage? in
            guard let ctx = CGContext(data: p.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                      space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
            return ctx.makeImage()
        }
        return (img.map(FrameImage.init), hist, Double(peak) / 255 * 100, Double(sat) / Double(max(n, 1)) * 100, target, sharp, hfd, focus)
    }
}

/// Camera frame -> 8-bit grey for the collimation service (Bayer cells averaged, longer side <= maxSide).
func greyFrame(_ f: RawFrame, maxSide: Int = 900) -> GreyFrame {
    let w = f.width, h = f.height
    let step = max(f.bayer != nil ? 2 : 1, Int((Double(max(w, h)) / Double(maxSide)).rounded(.up)))
    let ow = w / step, oh = h / step
    var out = Data(count: ow * oh)
    f.data.withUnsafeBytes { src in
        out.withUnsafeMutableBytes { dst in
            let d = dst.bindMemory(to: UInt8.self)
            for oy in 0..<oh {
                for ox in 0..<ow {
                    var acc = 0
                    for dy in 0..<step {
                        let row = (oy * step + dy) * w + ox * step
                        for dx in 0..<step {
                            acc += f.raw16 ? Int(src.load(fromByteOffset: (row + dx) * 2, as: UInt16.self) >> 8)
                                           : Int(src[row + dx])
                        }
                    }
                    d[oy * ow + ox] = UInt8(acc / (step * step))
                }
            }
        }
    }
    return GreyFrame(data: out, width: ow, height: oh)
}

/// Camera frame -> 8-bit Bayer mosaic for the ADC helper: every `step`-th 2 x 2 cell, so the longer
/// side stays <= maxSide (the service undoes the cells' own R/B offset). Nil for a mono camera.
func mosaicFrame(_ f: RawFrame, maxSide: Int = 800) -> (data: Data, width: Int, height: Int, step: Int)? {
    guard f.bayer != nil else { return nil }
    let step = max(1, Int((Double(max(f.width, f.height)) / Double(maxSide)).rounded(.up)))
    let cw = f.width / 2 / step, ch = f.height / 2 / step
    let ow = cw * 2, oh = ch * 2
    var out = Data(count: ow * oh)
    f.data.withUnsafeBytes { src in
        out.withUnsafeMutableBytes { dst in
            let d = dst.bindMemory(to: UInt8.self)
            for oy in 0..<oh {
                let sy = (oy / 2) * 2 * step + (oy & 1)
                for ox in 0..<ow {
                    let sx = (ox / 2) * 2 * step + (ox & 1)
                    let i = sy * f.width + sx
                    d[oy * ow + ox] = f.raw16 ? UInt8(src.load(fromByteOffset: i * 2, as: UInt16.self) >> 8) : src[i]
                }
            }
        }
    }
    return (out, ow, oh, step)
}

/// Sidecar metadata handed to the finishing queue (plain JSON values only).
private struct MetaBox: @unchecked Sendable {
    let value: [String: Any]
    init(_ v: [String: Any]) { value = v }
}

/// Band-pass detail inside a box of a grey image: 3 x 3 box smoothing, then a Laplacian with spacing 2,
/// RMS over pixels above `floor`, divided by their mean and x 100.
func bandDetail(_ c: [Float], cw: Int, x0: Int, x1: Int, y0: Int, y1: Int, floor: Float) -> Double? {
    let ch = c.count / max(cw, 1)
    let bx0 = max(4, x0), bx1 = min(cw - 5, x1), by0 = max(4, y0), by1 = min(ch - 5, y1)
    guard bx1 > bx0 + 4, by1 > by0 + 4 else { return nil }
    let ww = bx1 - bx0 + 7, hh = by1 - by0 + 7
    var b = [Float](repeating: 0, count: ww * hh)   // box-smoothed copy of the region (with a 3 px margin)
    for y in 0..<hh {
        for x in 0..<ww {
            let sy = by0 - 3 + y, sx = bx0 - 3 + x
            var acc: Float = 0
            for dy in -1...1 { for dx in -1...1 { acc += c[(sy + dy) * cw + sx + dx] } }
            b[y * ww + x] = acc / 9
        }
    }
    var l2 = 0.0, sum = 0.0, n = 0
    for y in 3..<(hh - 3) {
        for x in 3..<(ww - 3) {
            let i = y * ww + x, v = b[i]
            guard c[(by0 - 3 + y) * cw + bx0 - 3 + x] >= floor else { continue }
            let lap = 4 * v - b[i - 2] - b[i + 2] - b[i - 2 * ww] - b[i + 2 * ww]
            l2 += Double(lap * lap); sum += Double(v); n += 1
        }
    }
    return n > 50 && sum > 0 ? (l2 / Double(n)).squareRoot() / (sum / Double(n)) * 100 : nil
}
