import CSVBony
import Foundation

/// Phase 9f: SVBONY cameras (SV305, SV705C, SV905C, SV405CC, ...) through SVBONY's SDK, which works like ZWO's
/// (camera ids, ROI with start + bin, RAW8 / RAW16, blocking video reads). Not bundled: CameraSDKInstaller downloads
/// it when an SVBONY camera is connected. The pixel size needs an open camera, so details are read once and cached.
enum SVBonySDK {
    struct Loaded: @unchecked Sendable {
        let tag: String          // "sdk", or "Fake" for the self-test's fake SDK
        let lib: OpaquePointer
    }

    nonisolated(unsafe) private static var libs: [Loaded] = []
    nonisolated(unsafe) private static var triedFake = false
    nonisolated(unsafe) private static var loadError: String?
    nonisolated(unsafe) private static var infoCache: [String: CameraInfo] = [:]
    nonisolated(unsafe) static var openIDs: Set<String> = []
    static let lock = NSLock()

    /// Downloaded copy (Application Support), then $DEROT_SVBONY_SDK, then the repo's native/vendor/svbony (developers).
    static var path: String? {
        if let p = CameraSDKInstaller.installedPath(.svbony) { return p }
        var c: [String] = []
        if let e = ProcessInfo.processInfo.environment["DEROT_SVBONY_SDK"] { c.append(e) }
        if let repo = ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String {
            c.append(repo + "/native/vendor/svbony/libSVBCameraSDK.dylib")
        }
        return c.first { FileManager.default.fileExists(atPath: $0) }
    }

    /// Loads the SDK (tried again on each call until found: it may be downloaded meanwhile) and $DEROT_SVBONY_FAKE.
    @discardableResult static func load() -> String? {
        lock.withLock {
            var errors: [String] = []
            if !triedFake, let fake = ProcessInfo.processInfo.environment["DEROT_SVBONY_FAKE"] {
                triedFake = true
                if let l = open(fake, &errors) { libs.append(Loaded(tag: "Fake", lib: l)) }
            }
            if !libs.contains(where: { $0.tag == "sdk" }), loadError == nil || loadError!.hasPrefix("SVBONY SDK not installed"), let p = path {
                if let e = CameraSDKInstaller.preloadLibusb() { errors.append(e) }
                if let l = open(p, &errors) { libs.append(Loaded(tag: "sdk", lib: l)) }
            }
            if libs.isEmpty {
                loadError = errors.isEmpty ? "SVBONY SDK not installed: it is downloaded when an SVBONY camera is connected"
                                           : "Cannot load the SVBONY SDK: " + errors.joined(separator: "; ")
            } else { loadError = nil }
            return loadError
        }
    }

    private static func open(_ p: String, _ errors: inout [String]) -> OpaquePointer? {
        var buf = [CChar](repeating: 0, count: 512)
        if let l = svb_load(p, &buf, Int32(buf.count)) { return l }
        errors.append(String(decoding: buf.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
        return nil
    }

    static var loaded: [Loaded] { lock.withLock { libs } }

    static var version: String {
        guard load() == nil, let l = loaded.first(where: { $0.tag != "Fake" }) ?? loaded.first, let v = svb_sdk_version(l.lib) else { return "" }
        return String(cString: v)
    }

    static func cameras() -> [CameraInfo] {
        guard load() == nil else { return [] }
        var out: [CameraInfo] = []
        for l in loaded {
            for i in 0..<svb_count(l.lib) {
                var ci = svb_info()
                guard svb_info_at(l.lib, i, &ci) == 0 else { continue }
                let id = "svbony:\(l.tag):\(ci.CameraID)"
                if let cached = lock.withLock({ infoCache[id] }) { out.append(cached); continue }
                if lock.withLock({ openIDs.contains(id) }) { continue }
                if let info = probe(l.lib, ci, id: id) {
                    lock.withLock { infoCache[id] = info }
                    out.append(info)
                }
            }
        }
        return out
    }

    private static func probe(_ lib: OpaquePointer, _ ci: svb_info, id: String) -> CameraInfo? {
        let cid = ci.CameraID
        guard svb_open(lib, cid) == 0 else { return nil }
        defer { _ = svb_close(lib, cid) }
        var p = svb_property()
        guard svb_property_of(lib, cid, &p) == 0, p.MaxWidth >= 64, p.MaxHeight >= 64 else { return nil }
        var um: Float = 0
        _ = svb_pixel_size(lib, cid, &um)
        let model = cString(ci.FriendlyName)
        let bins = withUnsafeBytes(of: p.SupportedBins) { Array($0.bindMemory(to: Int32.self)) }.prefix { $0 != 0 }.map { Int($0) }
        let colour = p.IsColorCam != 0
        return CameraInfo(
            id: id, vendor: .svbony, model: model,
            name: model.uppercased().hasPrefix("SVBONY") ? model : "SVBONY \(model)",
            maxWidth: Int(p.MaxWidth), maxHeight: Int(p.MaxHeight),
            bayer: colour ? ["RGGB", "BGGR", "GRBG", "GBRG"][Int(p.BayerPattern) & 3] : nil,
            pixelUm: um > 0 ? (Double(um) * 1000).rounded() / 1000 : 2.9, bitDepth: Int(p.MaxBitDepth),
            bins: bins.isEmpty ? [1] : bins, usb3: cString(ci.PortType).contains("3"),
            raw16: formats(p).contains { $0 == Fmt.raw16 || $0 == Fmt.y16 },
            roiRule: RoiRule(width: 8, height: 2, x: 2, y: 2, minSize: 64))
    }

    enum Fmt { static let raw8: Int32 = 0, raw16: Int32 = 4, y8: Int32 = 5, y16: Int32 = 9 }

    static func formats(_ p: svb_property) -> [Int32] {
        withUnsafeBytes(of: p.SupportedVideoFormat) { Array($0.bindMemory(to: Int32.self)) }.prefix { $0 != -1 }.map { $0 }
    }

    static func cString<T>(_ tuple: T) -> String {
        withUnsafeBytes(of: tuple) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    }

    static func lib(for info: CameraInfo) -> (OpaquePointer, Int32)? {
        let parts = info.id.split(separator: ":").map(String.init)
        guard parts.count == 3, let id = Int32(parts[2]), let l = loaded.first(where: { $0.tag == parts[1] }) else { return nil }
        return (l.lib, id)
    }

    static func check(_ code: Int32, _ what: String) throws {
        guard code != 0 else { return }
        let names = ["ok", "invalid index", "invalid id", "invalid control type", "camera closed", "camera removed",
                     "invalid path", "invalid file format", "invalid size", "invalid image type", "out of boundary",
                     "timeout", "invalid sequence", "buffer too small", "video mode active", "exposure in progress",
                     "general error", "invalid mode"]
        let kind: CameraError.Kind = switch code {
        case 1, 2: .notFound
        case 5: .disconnected
        case 8, 9, 10, 16: .invalidValue
        case 11: .timeout
        default: .sdk
        }
        throw CameraError(message: "\(what): \(code < names.count ? names[Int(code)] : "error \(code)")", kind: kind)
    }

    /// SVB_CONTROL_TYPE numbers.
    enum Ctl: Int32 { case gain = 0, exposure = 1, flip = 7, blackLevel = 13, currentTemp = 16 }
}

struct SVBonyDriver: CameraDriver {
    var vendor: CameraVendor { .svbony }
    func load() -> String? { SVBonySDK.load() }
    var sdkVersion: String { SVBonySDK.version }
    func cameras() -> [CameraInfo] { SVBonySDK.cameras() }
    func device(_ info: CameraInfo) -> CameraDevice { SVBonyCamera(info) }
}

final class SVBonyCamera: CameraDevice, @unchecked Sendable {
    let info: CameraInfo
    private var lib: OpaquePointer?
    private var cid: Int32 = 0
    private var formats: [Int32] = []
    private var roi = (x: 0, y: 0, w: 0, h: 0, bin: 1)
    private var hasTemp = false

    init(_ info: CameraInfo) {
        self.info = info
        if let (l, id) = SVBonySDK.lib(for: info) { lib = l; cid = id }
    }

    private func l() throws -> OpaquePointer {
        guard let lib else { throw CameraError(message: "\(info.name): its SDK is not loaded", kind: .notFound) }
        return lib
    }

    func open() throws -> [CamControl: ControlRange] {
        let lib = try l()
        try SVBonySDK.check(svb_open(lib, cid), "Open \(info.name) (close other SVBONY programs)")
        SVBonySDK.lock.withLock { _ = SVBonySDK.openIDs.insert(info.id) }
        _ = svb_no_autosave(lib, cid)
        var p = svb_property()
        try SVBonySDK.check(svb_property_of(lib, cid, &p), "Read \(info.name)")
        formats = SVBonySDK.formats(p)
        try SVBonySDK.check(svb_mode_normal(lib, cid), "Video mode")
        var n: Int32 = 0
        try SVBonySDK.check(svb_controls(lib, cid, &n), "Read controls")
        let map: [Int32: CamControl] = [0: .gain, 1: .exposure, 7: .flip, 13: .offset, 16: .temperature]
        var out: [CamControl: ControlRange] = [:]
        for i in 0..<n {
            var c = svb_caps()
            guard svb_control_caps(lib, cid, i, &c) == 0, let k = map[c.ControlType] else { continue }
            let mn = Int(c.MinValue), mx = Int(c.MaxValue)
            out[k] = ControlRange(min: mn, max: max(mn, mx), def: min(max(Int(c.DefaultValue), mn), max(mn, mx)),
                                  writable: k == .temperature ? false : c.IsWritable != 0)
        }
        hasTemp = out[.temperature] != nil
        return out
    }

    func close() {
        guard let lib else { return }
        _ = svb_stop(lib, cid)
        _ = svb_close(lib, cid)
        SVBonySDK.lock.withLock { _ = SVBonySDK.openIDs.remove(info.id) }
    }

    func setControl(_ c: CamControl, _ value: Int) throws {
        let lib = try l()
        let ctl: SVBonySDK.Ctl
        switch c {
        case .exposure: ctl = .exposure
        case .gain: ctl = .gain
        case .offset: ctl = .blackLevel
        case .flip: ctl = .flip
        default: return
        }
        try SVBonySDK.check(svb_set(lib, cid, ctl.rawValue, value), "Set \(c)")
    }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        let lib = try l()
        let colour = info.bayer != nil
        let fmt: Int32 = raw16 ? (formats.contains(SVBonySDK.Fmt.raw16) || colour ? SVBonySDK.Fmt.raw16 : SVBonySDK.Fmt.y16)
                               : (formats.contains(SVBonySDK.Fmt.raw8) || colour ? SVBonySDK.Fmt.raw8 : SVBonySDK.Fmt.y8)
        try SVBonySDK.check(svb_image_type(lib, cid, fmt), raw16 ? "RAW16" : "RAW8")
        roi = (0, 0, width, height, bin)
        try SVBonySDK.check(svb_roi(lib, cid, 0, 0, Int32(width), Int32(height), Int32(bin)), "Set ROI \(width) x \(height) bin \(bin)")
    }

    func setStart(x: Int, y: Int) throws {
        let lib = try l()
        roi.x = x; roi.y = y
        try SVBonySDK.check(svb_roi(lib, cid, Int32(x), Int32(y), Int32(roi.w), Int32(roi.h), Int32(roi.bin)), "Move ROI")
    }

    func startVideo() throws { let lib = try l(); try SVBonySDK.check(svb_start(lib, cid), "Start video") }
    func stopVideo() { if let lib { _ = svb_stop(lib, cid) } }

    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let lib = try l()
        let r = svb_read(lib, cid, buffer.assumingMemoryBound(to: UInt8.self), size, Int32(waitMs))
        if r == 11 { return false }   // timeout
        try SVBonySDK.check(r, "Read frame")
        return true
    }

    func temperature() -> Double? {
        guard let lib, hasTemp else { return nil }
        var v = 0
        return svb_get(lib, cid, SVBonySDK.Ctl.currentTemp.rawValue, &v) == 0 ? Double(v) / 10 : nil
    }

    func droppedFrames() -> Int {
        guard let lib else { return 0 }
        var d: Int32 = 0
        return svb_dropped(lib, cid, &d) == 0 ? Int(d) : 0
    }
}
