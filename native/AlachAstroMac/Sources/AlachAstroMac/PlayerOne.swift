import CPlayerOne
import Foundation

/// Phase 9d: Player One Astronomy cameras (Mars, Neptune, Uranus, Saturn, Apollo, Ares, Poseidon, Zeus...) through
/// Player One's SDK (CPlayerOne shim). The SDK works like ZWO's: camera ids, ROI size (width % 4, height % 2) +
/// start position in binned pixels, RAW8 / RAW16 (full 16-bit range), video mode with blocking reads.

enum PlayerOneSDK {
    struct Loaded: @unchecked Sendable {
        let tag: String          // "sdk", or "Fake" for the self-test's fake SDK
        let lib: OpaquePointer
    }

    nonisolated(unsafe) private static var libs: [Loaded] = []
    nonisolated(unsafe) private static var loadError: String?
    nonisolated(unsafe) private static var tried = false
    private static let lock = NSLock()

    /// App bundle (Contents/Frameworks), then $DEROT_PLAYERONE_SDK (the dylib), then the repo's native/vendor/playerone.
    static var path: String? {
        var c: [String] = []
        if let fw = Bundle.main.privateFrameworksPath { c.append(fw + "/libPlayerOneCamera.dylib") }
        if let e = ProcessInfo.processInfo.environment["DEROT_PLAYERONE_SDK"] { c.append(e) }
        if let repo = ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String {
            c.append(repo + "/native/vendor/playerone/libPlayerOneCamera.dylib")
        }
        return c.first { FileManager.default.fileExists(atPath: $0) }
    }

    /// Loads the SDK (and $DEROT_PLAYERONE_FAKE, the test SDK); nil when at least one loaded.
    @discardableResult static func load() -> String? {
        lock.withLock {
            if tried { return loadError }
            tried = true
            var found: [(String, String)] = path.map { [("sdk", $0)] } ?? []
            if let fake = ProcessInfo.processInfo.environment["DEROT_PLAYERONE_FAKE"] { found.append(("Fake", fake)) }
            var errors: [String] = []
            for (tag, p) in found {
                var buf = [CChar](repeating: 0, count: 512)
                if let l = poa_load(p, &buf, Int32(buf.count)) {
                    libs.append(Loaded(tag: tag, lib: l))
                } else {
                    errors.append(String(decoding: buf.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
                }
            }
            if libs.isEmpty {
                loadError = found.isEmpty ? "Player One SDK not installed (run: uv run python scripts/camera_sdks.py fetch playerone)"
                                          : "Cannot load the Player One SDK: " + errors.joined(separator: "; ")
            }
            return loadError
        }
    }

    static var loaded: [Loaded] { lock.withLock { libs } }

    static var version: String {
        let all = loaded
        guard load() == nil, let l = all.first(where: { $0.tag != "Fake" }) ?? all.first, let v = poa_sdk_version(l.lib) else { return "" }
        return String(cString: v)
    }

    static func cameras() -> [CameraInfo] {
        guard load() == nil else { return [] }
        var out: [CameraInfo] = []
        let patterns = ["RGGB", "BGGR", "GRBG", "GBRG"]
        for l in loaded {
            for i in 0..<Int(poa_camera_count(l.lib)) {
                var p = poa_properties()
                guard poa_camera_properties(l.lib, Int32(i), &p) == 0 else { continue }
                let model = cString(p.cameraModelName)
                let bins = withUnsafeBytes(of: p.bins) { Array($0.bindMemory(to: Int32.self)) }.prefix { $0 != 0 }.map { Int($0) }
                let fmts = withUnsafeBytes(of: p.imgFormats) { Array($0.bindMemory(to: Int32.self)) }.prefix { $0 != -1 }
                let colour = p.isColorCamera != 0 && p.bayerPattern >= 0
                out.append(CameraInfo(
                    id: "playerone:\(l.tag):\(p.cameraID)", vendor: .playerOne, model: model,
                    name: model.lowercased().hasPrefix("player") ? model : "Player One \(model)",
                    maxWidth: Int(p.maxWidth), maxHeight: Int(p.maxHeight),
                    bayer: colour ? patterns[Int(p.bayerPattern) & 3] : nil,
                    pixelUm: (p.pixelSize * 1000).rounded() / 1000, bitDepth: Int(p.bitDepth), bins: bins.isEmpty ? [1] : bins,
                    usb3: p.isUSB3Speed != 0, raw16: fmts.contains(1), cooler: p.isHasCooler != 0,
                    roiRule: RoiRule(width: 4, height: 2, x: 2, y: 2, minSize: 64)))
            }
        }
        return out
    }

    static func lib(for info: CameraInfo) -> (OpaquePointer, Int32)? {
        let parts = info.id.split(separator: ":").map(String.init)
        guard parts.count == 3, let id = Int32(parts[2]), let l = loaded.first(where: { $0.tag == parts[1] }) else { return nil }
        return (l.lib, id)
    }

    static func cString<T>(_ tuple: T) -> String {
        withUnsafeBytes(of: tuple) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    }

    static func check(_ lib: OpaquePointer, _ code: Int32, _ what: String) throws {
        guard code != 0 else { return }
        let name = poa_error_string(lib, code).map { String(cString: $0) } ?? "error \(code)"
        let kind: CameraError.Kind = switch code {
        case 1, 2, 5: .notFound          // invalid index / id, device not found
        case 3, 4, 6: .invalidValue      // invalid config / argument, out of limit
        case 9: .timeout
        case 15: .busy                   // access denied
        case 16: .disconnected           // operation failed (often a pulled cable)
        default: .sdk
        }
        throw CameraError(message: "\(what): \(name)", kind: kind)
    }

    /// POAConfig numbers (PlayerOneCamera.h).
    enum Conf: Int32 {
        case exposure = 0, gain = 1, temperature = 3, wbR = 4, wbB = 6, offset = 7
        case flipNone = 22, flipHori = 23, flipVert = 24, flipBoth = 25, frameLimit = 26, usbBandwidth = 28
    }
}

struct PlayerOneDriver: CameraDriver {
    var vendor: CameraVendor { .playerOne }
    func load() -> String? { PlayerOneSDK.load() }
    var sdkVersion: String { PlayerOneSDK.version }
    func cameras() -> [CameraInfo] { PlayerOneSDK.cameras() }
    func device(_ info: CameraInfo) -> CameraDevice { PlayerOneCamera(info) }
}

final class PlayerOneCamera: CameraDevice, @unchecked Sendable {
    let info: CameraInfo
    private var lib: OpaquePointer?
    private var cid: Int32 = 0

    init(_ info: CameraInfo) {
        self.info = info
        if let (l, id) = PlayerOneSDK.lib(for: info) { lib = l; cid = id }
    }

    private func l() throws -> OpaquePointer {
        guard let lib else { throw CameraError(message: "\(info.name): its SDK is not loaded", kind: .notFound) }
        return lib
    }

    func open() throws -> [CamControl: ControlRange] {
        let lib = try l()
        try PlayerOneSDK.check(lib, poa_open(lib, cid), "Open \(info.name) (close the Player One program if it holds the camera)")
        try PlayerOneSDK.check(lib, poa_init(lib, cid), "Initialise \(info.name)")
        _ = poa_set_config(lib, cid, PlayerOneSDK.Conf.frameLimit.rawValue, 0)
        var n: Int32 = 0
        try PlayerOneSDK.check(lib, poa_configs_count(lib, cid, &n), "Read controls")
        let map: [Int32: CamControl] = [0: .exposure, 1: .gain, 3: .temperature, 7: .offset, 28: .bandwidth]
        var out: [CamControl: ControlRange] = [:]
        for i in 0..<n {
            var a = poa_config_attributes()
            guard poa_config_attrs(lib, cid, i, &a) == 0, let k = map[a.configID] else { continue }
            if a.valueType == 1 {   // float (temperature, °C): our range is in tenths
                out[k] = ControlRange(min: Int(a.minValue.floatValue * 10), max: Int(a.maxValue.floatValue * 10),
                                      def: Int(a.defaultValue.floatValue * 10), writable: a.isWritable != 0)
            } else {
                out[k] = ControlRange(min: a.minValue.intValue, max: a.maxValue.intValue, def: a.defaultValue.intValue,
                                      writable: a.isWritable != 0)
            }
        }
        out[.flip] = ControlRange(min: 0, max: 3, def: 0, writable: true)
        return out
    }

    func close() {
        guard let lib else { return }
        _ = poa_stop(lib, cid)
        _ = poa_close(lib, cid)
    }

    func setControl(_ c: CamControl, _ value: Int) throws {
        let lib = try l()
        let conf: PlayerOneSDK.Conf
        switch c {
        case .exposure: conf = .exposure
        case .gain: conf = .gain
        case .offset: conf = .offset
        case .bandwidth: conf = .usbBandwidth
        case .flip: conf = [.flipNone, .flipHori, .flipVert, .flipBoth][value & 3]
        default: return
        }
        try PlayerOneSDK.check(lib, poa_set_config(lib, cid, conf.rawValue, c == .flip ? 1 : Double(value)), "Set \(c)")
    }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        let lib = try l()
        try PlayerOneSDK.check(lib, poa_set_bin(lib, cid, Int32(bin)), "Binning \(bin)")
        try PlayerOneSDK.check(lib, poa_set_format(lib, cid, raw16 ? 1 : 0), raw16 ? "RAW16" : "RAW8")
        try PlayerOneSDK.check(lib, poa_set_size(lib, cid, Int32(width), Int32(height)), "Set ROI \(width) x \(height) bin \(bin)")
    }

    func setStart(x: Int, y: Int) throws {
        let lib = try l()
        try PlayerOneSDK.check(lib, poa_set_start(lib, cid, Int32(x), Int32(y)), "Move ROI")
    }

    func startVideo() throws { let lib = try l(); try PlayerOneSDK.check(lib, poa_start(lib, cid), "Start video") }
    func stopVideo() { if let lib { _ = poa_stop(lib, cid) } }

    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let lib = try l()
        let r = poa_get_image(lib, cid, buffer.assumingMemoryBound(to: UInt8.self), size, Int32(waitMs))
        if r == 9 { return false }   // timeout
        try PlayerOneSDK.check(lib, r, "Read frame")
        return true
    }

    func temperature() -> Double? {
        guard let lib else { return nil }
        var v = poa_value()
        return poa_get_config(lib, cid, PlayerOneSDK.Conf.temperature.rawValue, &v) == 0 ? v.floatValue : nil
    }

    func droppedFrames() -> Int {
        guard let lib else { return 0 }
        var d: Int32 = 0
        return poa_dropped(lib, cid, &d) == 0 ? Int(d) : 0
    }
}
