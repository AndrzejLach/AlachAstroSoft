import CZWO
import Foundation

/// Phase 8a: the camera itself (ZWO SDK) or a simulated one behind one protocol, so the Capture
/// tab, Collimate's camera source and the self-test all run the same code. Design: docs/design/capture.md.

struct CameraInfo: Identifiable, Hashable, Sendable {
    let id: String            // "zwo:<camera id>" or "sim:<scene>"
    let name: String
    let maxWidth: Int
    let maxHeight: Int
    let bayer: String?        // "RGGB" ... ; nil = mono
    let pixelUm: Double
    let bitDepth: Int
    let bins: [Int]
    let usb3: Bool
    let raw16: Bool
    let simulated: Bool
}

/// SDK control numbers (ASICamera2.h ASI_CONTROL_TYPE).
enum CamControl: Int, CaseIterable, Sendable {
    case gain = 0, exposure = 1, gamma = 2, wbR = 3, wbB = 4, offset = 5, bandwidth = 6
    case temperature = 8, flip = 9, highSpeed = 14
}

struct ControlRange: Hashable, Sendable {
    let min: Int
    let max: Int
    let def: Int
    let writable: Bool
    func clamp(_ v: Int) -> Int { Swift.min(Swift.max(v, min), max) }
}

/// What the person sets; kept between launches. Defaults = the owner's usual ASICap capture.
struct CameraSettings: Codable, Equatable, Sendable {
    var exposureUs = 20_000
    var gain = 300
    var offset = 1
    var bandwidth = 100
    var highSpeed = false
    var raw16 = false
    var width = 480
    var height = 480
    var bin = 1
    var flip = 0               // 0 none, 1 horizontal, 2 vertical, 3 both
    var wbR = 52
    var wbB = 95
    var gamma = 50
    /// ROI centre as a fraction of the sensor (0.5, 0.5 = middle).
    var centerX = 0.5
    var centerY = 0.5

    static let key = "captureSettings"
    static func load() -> CameraSettings {
        guard let d = UserDefaults.standard.data(forKey: key),
              let s = try? JSONDecoder().decode(CameraSettings.self, from: d) else { return CameraSettings() }
        return s
    }
    func save() { UserDefaults.standard.set(try? JSONEncoder().encode(self), forKey: Self.key) }

    var bytesPerPixel: Int { raw16 ? 2 : 1 }

    /// ROI the SDK accepts: width a multiple of 8, height of 2, inside the (binned) sensor.
    func roi(for info: CameraInfo) -> (w: Int, h: Int, x: Int, y: Int) {
        let sw = info.maxWidth / bin, sh = info.maxHeight / bin
        let w = max(64, min(sw, width) / 8 * 8)
        let h = max(64, min(sh, height) / 2 * 2)
        let x = min(max(0, Int((centerX * Double(sw)).rounded()) - w / 2), sw - w) / 2 * 2
        let y = min(max(0, Int((centerY * Double(sh)).rounded()) - h / 2), sh - h) / 2 * 2
        return (w, h, x, y)
    }
}

struct CameraError: LocalizedError {
    let message: String
    var errorDescription: String? { message }

    static let names = ["success", "invalid index (no camera)", "invalid id", "invalid control", "camera closed",
                        "camera removed", "invalid path", "invalid file format", "invalid size", "invalid image type",
                        "start position out of bounds", "timeout", "invalid sequence (stop capture first)",
                        "buffer too small", "video mode active", "exposure in progress", "general error",
                        "invalid mode"]

    static func check(_ code: Int32, _ what: String) throws {
        guard code != 0 else { return }
        let name = Int(code) < names.count ? names[Int(code)] : "error \(code)"
        throw CameraError(message: "\(what): \(name)")
    }
}

/// One camera. Calls come from the controller's capture thread and the main actor, never at once
/// for the same call kind; the SDK itself is thread-safe per camera.
protocol CameraDevice: AnyObject, Sendable {
    var info: CameraInfo { get }
    /// Opens and initialises; returns the writable / readable controls the camera has.
    func open() throws -> [CamControl: ControlRange]
    func close()
    func setControl(_ c: CamControl, _ value: Int) throws
    /// Only while video is stopped.
    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws
    func setStart(x: Int, y: Int) throws
    func startVideo() throws
    func stopVideo()
    /// Fills `buffer` with the next frame; false on timeout.
    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool
    func temperature() -> Double?
    func droppedFrames() -> Int
}

// MARK: - ZWO SDK

enum ZWOSDK {
    nonisolated(unsafe) private static var loadError: String?
    nonisolated(unsafe) private static var tried = false
    private static let lock = NSLock()

    /// App bundle (Contents/Frameworks), then $DEROT_ZWO_SDK, then the repo's native/vendor/zwo (dev builds).
    static var candidates: [String] {
        var c: [String] = []
        if let fw = Bundle.main.privateFrameworksPath { c.append(fw + "/libASICamera2.dylib") }
        if let e = ProcessInfo.processInfo.environment["DEROT_ZWO_SDK"] { c.append(e) }
        if let repo = ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String {
            c.append(repo + "/native/vendor/zwo/libASICamera2.dylib")
        }
        return c
    }

    /// Loads once; nil when ready, else why not.
    @discardableResult static func load() -> String? {
        lock.withLock {
            if tried { return loadError }
            tried = true
            guard let path = candidates.first(where: { FileManager.default.fileExists(atPath: $0) }) else {
                loadError = "ZWO camera SDK not installed (run scripts/fetch_zwo_sdk.sh)"
                return loadError
            }
            var buf = [CChar](repeating: 0, count: 512)
            if zwo_load(path, &buf, Int32(buf.count)) != 0 {
                loadError = "Cannot load the ZWO SDK: " + String(decoding: buf.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
            }
            return loadError
        }
    }

    static var version: String {
        guard load() == nil, let v = zwo_sdk_version() else { return "" }
        return String(cString: v)
    }

    static func cameras() -> [CameraInfo] {
        guard load() == nil else { return [] }
        let n = Int(zwo_num_cameras())
        var out: [CameraInfo] = []
        for i in 0..<n {
            var p = zwo_camera_info()
            guard zwo_camera_property(Int32(i), &p) == 0 else { continue }
            let name = withUnsafeBytes(of: p.Name) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
            let bins = withUnsafeBytes(of: p.SupportedBins) { Array($0.bindMemory(to: Int32.self)) }.prefix { $0 != 0 }.map { Int($0) }
            let fmts = withUnsafeBytes(of: p.SupportedVideoFormat) { Array($0.bindMemory(to: Int32.self)) }.prefix { $0 != -1 }
            let patterns = ["RGGB", "BGGR", "GRBG", "GBRG"]
            out.append(CameraInfo(id: "zwo:\(p.CameraID)", name: name, maxWidth: p.MaxWidth, maxHeight: p.MaxHeight,
                                  bayer: p.IsColorCam != 0 ? patterns[Int(p.BayerPattern) & 3] : nil,
                                  pixelUm: p.PixelSize, bitDepth: Int(p.BitDepth), bins: bins.isEmpty ? [1] : bins,
                                  usb3: p.IsUSB3Host != 0, raw16: fmts.contains(2), simulated: false))
        }
        return out
    }
}

final class ZWOCamera: CameraDevice, @unchecked Sendable {
    let info: CameraInfo
    private let cid: Int32

    init(_ info: CameraInfo) {
        self.info = info
        cid = Int32(info.id.split(separator: ":").last.flatMap { Int($0) } ?? 0)
    }

    func open() throws -> [CamControl: ControlRange] {
        try CameraError.check(zwo_open(cid), "Open \(info.name) (close ASICap if it holds the camera)")
        try CameraError.check(zwo_init(cid), "Initialise \(info.name)")
        var n: Int32 = 0
        try CameraError.check(zwo_num_controls(cid, &n), "Read controls")
        var out: [CamControl: ControlRange] = [:]
        for i in 0..<n {
            var c = zwo_control_caps()
            guard zwo_get_control_caps(cid, i, &c) == 0, let k = CamControl(rawValue: Int(c.ControlType)) else { continue }
            out[k] = ControlRange(min: c.MinValue, max: c.MaxValue, def: c.DefaultValue, writable: c.IsWritable != 0)
        }
        return out
    }

    func close() { _ = zwo_stop_video(cid); _ = zwo_close(cid) }

    func setControl(_ c: CamControl, _ value: Int) throws {
        try CameraError.check(zwo_set_control(cid, Int32(c.rawValue), value, 0), "Set \(c)")
    }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        try CameraError.check(zwo_set_roi(cid, Int32(width), Int32(height), Int32(bin), raw16 ? 2 : 0),
                              "Set ROI \(width) x \(height) bin \(bin)")
    }

    func setStart(x: Int, y: Int) throws {
        try CameraError.check(zwo_set_start(cid, Int32(x), Int32(y)), "Move ROI")
    }

    func startVideo() throws { try CameraError.check(zwo_start_video(cid), "Start video") }
    func stopVideo() { _ = zwo_stop_video(cid) }

    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let r = zwo_get_video(cid, buffer.assumingMemoryBound(to: UInt8.self), size, Int32(waitMs))
        if r == 11 { return false }   // timeout
        try CameraError.check(r, "Read frame")
        return true
    }

    func temperature() -> Double? {
        var v = 0, a: Int32 = 0
        return zwo_get_control(cid, Int32(CamControl.temperature.rawValue), &v, &a) == 0 ? Double(v) / 10 : nil
    }

    func droppedFrames() -> Int {
        var d: Int32 = 0
        return zwo_dropped(cid, &d) == 0 ? Int(d) : 0
    }
}
