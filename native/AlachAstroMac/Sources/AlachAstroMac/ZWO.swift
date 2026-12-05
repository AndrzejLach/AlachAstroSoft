import CZWO
import Foundation

/// ZWO ASI cameras through ZWO's SDK (libASICamera2, loaded with dlopen through the CZWO shim).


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
                loadError = "ZWO camera SDK not installed (run: uv run python scripts/camera_sdks.py fetch zwo)"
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
        return String(cString: v).replacingOccurrences(of: ", ", with: ".")
    }

    /// ASI_ERROR_CODE names, for messages.
    static let errorNames = ["success", "invalid index (no camera)", "invalid id", "invalid control", "camera closed",
                             "camera removed", "invalid path", "invalid file format", "invalid size", "invalid image type",
                             "start position out of bounds", "timeout", "invalid sequence (stop capture first)",
                             "buffer too small", "video mode active", "exposure in progress", "general error",
                             "invalid mode"]

    static func check(_ code: Int32, _ what: String) throws {
        guard code != 0 else { return }
        let name = Int(code) < errorNames.count ? errorNames[Int(code)] : "error \(code)"
        let kind: CameraError.Kind = switch code {
        case 1, 2: .notFound
        case 4, 5: .disconnected
        case 3, 8, 9, 10: .invalidValue
        case 11: .timeout
        default: .sdk
        }
        throw CameraError(message: "\(what): \(name)", kind: kind)
    }

    /// Our controls -> ASI_CONTROL_TYPE (ASICamera2.h).
    static let controlNumbers: [CamControl: Int32] = [
        .gain: 0, .exposure: 1, .gamma: 2, .wbR: 3, .wbB: 4, .offset: 5, .bandwidth: 6,
        .temperature: 8, .flip: 9, .highSpeed: 14,
    ]
    static let controlsByNumber = Dictionary(uniqueKeysWithValues: controlNumbers.map { ($1, $0) })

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
            let model = name.hasPrefix("ZWO ") ? String(name.dropFirst(4)) : name
            out.append(CameraInfo(id: "zwo:\(p.CameraID)", vendor: .zwo, model: model, name: name,
                                  maxWidth: p.MaxWidth, maxHeight: p.MaxHeight,
                                  bayer: p.IsColorCam != 0 ? patterns[Int(p.BayerPattern) & 3] : nil,
                                  pixelUm: p.PixelSize, bitDepth: Int(p.BitDepth), bins: bins.isEmpty ? [1] : bins,
                                  usb3: p.IsUSB3Host != 0, raw16: fmts.contains(2), cooler: p.IsCoolerCam != 0,
                                  roiRule: RoiRule(width: 8, height: 2, x: 2, y: 2)))
        }
        return out
    }
}

struct ZWODriver: CameraDriver {
    var vendor: CameraVendor { .zwo }
    func load() -> String? { ZWOSDK.load() }
    var sdkVersion: String { ZWOSDK.version }
    func cameras() -> [CameraInfo] { ZWOSDK.cameras() }
    func device(_ info: CameraInfo) -> CameraDevice { ZWOCamera(info) }
}

final class ZWOCamera: CameraDevice, @unchecked Sendable {
    let info: CameraInfo
    private let cid: Int32

    init(_ info: CameraInfo) {
        self.info = info
        cid = Int32(info.id.split(separator: ":").last.flatMap { Int($0) } ?? 0)
    }

    func open() throws -> [CamControl: ControlRange] {
        try ZWOSDK.check(zwo_open(cid), "Open \(info.name) (close ASICap if it holds the camera)")
        try ZWOSDK.check(zwo_init(cid), "Initialise \(info.name)")
        var n: Int32 = 0
        try ZWOSDK.check(zwo_num_controls(cid, &n), "Read controls")
        var out: [CamControl: ControlRange] = [:]
        for i in 0..<n {
            var c = zwo_control_caps()
            guard zwo_get_control_caps(cid, i, &c) == 0, let k = ZWOSDK.controlsByNumber[Int32(c.ControlType)] else { continue }
            out[k] = ControlRange(min: c.MinValue, max: c.MaxValue, def: c.DefaultValue, writable: c.IsWritable != 0)
        }
        return out
    }

    func close() { _ = zwo_stop_video(cid); _ = zwo_close(cid) }

    func setControl(_ c: CamControl, _ value: Int) throws {
        guard let n = ZWOSDK.controlNumbers[c] else { return }
        try ZWOSDK.check(zwo_set_control(cid, n, value, 0), "Set \(c)")
    }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        try ZWOSDK.check(zwo_set_roi(cid, Int32(width), Int32(height), Int32(bin), raw16 ? 2 : 0),
                              "Set ROI \(width) x \(height) bin \(bin)")
    }

    func setStart(x: Int, y: Int) throws {
        try ZWOSDK.check(zwo_set_start(cid, Int32(x), Int32(y)), "Move ROI")
    }

    func startVideo() throws { try ZWOSDK.check(zwo_start_video(cid), "Start video") }
    func stopVideo() { _ = zwo_stop_video(cid) }

    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let r = zwo_get_video(cid, buffer.assumingMemoryBound(to: UInt8.self), size, Int32(waitMs))
        if r == 11 { return false }   // timeout
        try ZWOSDK.check(r, "Read frame")
        return true
    }

    func temperature() -> Double? {
        var v = 0, a: Int32 = 0
        return zwo_get_control(cid, 8, &v, &a) == 0 ? Double(v) / 10 : nil
    }

    func droppedFrames() -> Int {
        var d: Int32 = 0
        return zwo_dropped(cid, &d) == 0 ? Int(d) : 0
    }
}
