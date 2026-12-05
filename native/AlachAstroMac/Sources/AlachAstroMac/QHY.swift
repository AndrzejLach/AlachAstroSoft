import CQHY
import Foundation

/// Phase 9e: QHYCCD cameras (QHY5III, QHY462C, QHY678, ...) through QHY's SDK in live (video) mode. The SDK is not
/// bundled: CameraSDKInstaller downloads it when a QHY camera is connected. Firmware for cameras that need an upload
/// is built into the SDK (OSXInitQHYCCDFirmwareArray). Camera details need an open camera, so they are read once
/// per camera and cached.
enum QHYSDK {
    struct Loaded: @unchecked Sendable {
        let tag: String          // "sdk", or "Fake" for the self-test's fake SDK
        let lib: OpaquePointer
    }

    nonisolated(unsafe) private static var libs: [Loaded] = []
    nonisolated(unsafe) private static var triedFake = false
    nonisolated(unsafe) private static var loadError: String?
    nonisolated(unsafe) private static var infoCache: [String: CameraInfo] = [:]
    /// Cameras opened by a QHYCamera (never opened again to read details).
    nonisolated(unsafe) static var openIDs: Set<String> = []
    static let lock = NSLock()

    /// Downloaded copy (Application Support), then $DEROT_QHY_SDK, then the repo's native/vendor/qhy (developers).
    static var path: String? {
        if let p = CameraSDKInstaller.installedPath(.qhy) { return p }
        var c: [String] = []
        if let e = ProcessInfo.processInfo.environment["DEROT_QHY_SDK"] { c.append(e) }
        if let repo = ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String {
            c.append(repo + "/native/vendor/qhy/libqhyccd.dylib")
        }
        return c.first { FileManager.default.fileExists(atPath: $0) }
    }

    /// Loads the SDK (tried again on each call until found: it may be downloaded meanwhile) and $DEROT_QHY_FAKE.
    @discardableResult static func load() -> String? {
        lock.withLock {
            var errors: [String] = []
            if !triedFake, let fake = ProcessInfo.processInfo.environment["DEROT_QHY_FAKE"] {
                triedFake = true
                if let l = open(fake, &errors) { libs.append(Loaded(tag: "Fake", lib: l)) }
            }
            if !libs.contains(where: { $0.tag == "sdk" }), loadError == nil || loadError!.hasPrefix("QHY SDK not installed"), let p = path {
                if let e = CameraSDKInstaller.preloadLibusb() { errors.append(e) }
                if let l = open(p, &errors) { libs.append(Loaded(tag: "sdk", lib: l)) }
            }
            if libs.isEmpty {
                loadError = errors.isEmpty ? "QHY SDK not installed: it is downloaded when a QHY camera is connected"
                                           : "Cannot load the QHY SDK: " + errors.joined(separator: "; ")
            } else { loadError = nil }
            return loadError
        }
    }

    private static func open(_ p: String, _ errors: inout [String]) -> OpaquePointer? {
        var buf = [CChar](repeating: 0, count: 512)
        if let l = qhy_load(p, &buf, Int32(buf.count)) { return l }
        errors.append(String(decoding: buf.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
        return nil
    }

    static var loaded: [Loaded] { lock.withLock { libs } }

    static var version: String {
        guard load() == nil, let l = loaded.first(where: { $0.tag != "Fake" }) ?? loaded.first else { return "" }
        var buf = [CChar](repeating: 0, count: 64)
        qhy_sdk_version(l.lib, &buf, Int32(buf.count))
        return String(cString: buf)
    }

    /// Control ids (qhyccdstruct.h CONTROL_ID).
    enum Ctl: Int32 {
        case gain = 6, offset = 7, exposure = 8, usbTraffic = 12, curTemp = 14, cooler = 18, color = 20
        case bin2 = 22, bin3 = 23, bin4 = 24, bits8 = 34, bits16 = 35, actualBits = 55
    }

    static func cameras() -> [CameraInfo] {
        guard load() == nil else { return [] }
        var out: [CameraInfo] = []
        for l in loaded {
            if l.tag != "Fake" { qhy_firmware(l.lib) }
            var n = qhy_scan(l.lib)
            if n == 0, l.tag != "Fake", CameraSDKInstaller.usbVendors().contains(0x1618) {
                Thread.sleep(forTimeInterval: 3)   // a camera that just took its firmware reconnects
                n = qhy_scan(l.lib)
            }
            for i in 0..<n {
                var idBuf = [CChar](repeating: 0, count: 64)
                guard qhy_id(l.lib, i, &idBuf) == QHY_SUCCESS else { continue }
                let qid = String(cString: idBuf), id = "qhy:\(l.tag):\(qid)"
                if let cached = lock.withLock({ infoCache[id] }) { out.append(cached); continue }
                if lock.withLock({ openIDs.contains(id) }) { continue }
                if let info = probe(l.lib, qid: qid, id: id) {
                    lock.withLock { infoCache[id] = info }
                    out.append(info)
                }
            }
        }
        return out
    }

    /// Opens the camera briefly for its size, pixel size, Bayer pattern and bins.
    private static func probe(_ lib: OpaquePointer, qid: String, id: String) -> CameraInfo? {
        var idBuf = Array(qid.utf8CString), model = [CChar](repeating: 0, count: 64)
        _ = qhy_model(lib, &idBuf, &model)
        let modelName = String(cString: model).isEmpty ? String(qid.split(separator: "-").first ?? Substring(qid)) : String(cString: model)
        guard let h = qhy_open(lib, &idBuf) else { return nil }
        defer { _ = qhy_close(lib, h) }
        _ = qhy_stream_mode(lib, h, 1)
        guard qhy_init(lib, h) == QHY_SUCCESS else { return nil }
        var cw = 0.0, ch = 0.0, pw = 0.0, ph = 0.0, w: UInt32 = 0, ht: UInt32 = 0, bpp: UInt32 = 0
        guard qhy_chip_info(lib, h, &cw, &ch, &w, &ht, &pw, &ph, &bpp) == QHY_SUCCESS, w >= 64, ht >= 64 else { return nil }
        let bayerCode = qhy_available(lib, h, Ctl.color.rawValue)   // 1 GB, 2 GR, 3 BG, 4 RG
        let bayer: String? = (1...4).contains(bayerCode) ? ["GBRG", "GRBG", "BGGR", "RGGB"][Int(bayerCode) - 1] : nil
        var bins = [1]
        for (b, c) in [(2, Ctl.bin2), (3, .bin3), (4, .bin4)] where qhy_available(lib, h, c.rawValue) == QHY_SUCCESS { bins.append(b) }
        var bits = 12
        if qhy_available(lib, h, Ctl.actualBits.rawValue) == QHY_SUCCESS {
            let b = Int(qhy_get(lib, h, Ctl.actualBits.rawValue))
            if (8...16).contains(b) { bits = b }
        }
        return CameraInfo(
            id: id, vendor: .qhy, model: modelName,
            name: modelName.uppercased().hasPrefix("QHY") ? modelName : "QHY \(modelName)",
            maxWidth: Int(w), maxHeight: Int(ht), bayer: bayer,
            pixelUm: (pw * 1000).rounded() / 1000, bitDepth: bits, bins: bins, usb3: true,
            raw16: qhy_available(lib, h, Ctl.bits16.rawValue) == QHY_SUCCESS,
            cooler: qhy_available(lib, h, Ctl.cooler.rawValue) == QHY_SUCCESS,
            roiRule: RoiRule(width: 4, height: 2, x: 2, y: 2, minSize: 64))
    }

    static func lib(for info: CameraInfo) -> (OpaquePointer, String)? {
        let parts = info.id.split(separator: ":", maxSplits: 2).map(String.init)
        guard parts.count == 3, let l = loaded.first(where: { $0.tag == parts[1] }) else { return nil }
        return (l.lib, parts[2])
    }

    static func check(_ code: UInt32, _ what: String) throws {
        guard code != QHY_SUCCESS else { return }
        throw CameraError(message: "\(what): QHY SDK error \(code == QHY_ERROR ? "-1" : String(code))", kind: .sdk)
    }
}

struct QHYDriver: CameraDriver {
    var vendor: CameraVendor { .qhy }
    func load() -> String? { QHYSDK.load() }
    var sdkVersion: String { QHYSDK.version }
    func cameras() -> [CameraInfo] { QHYSDK.cameras() }
    func device(_ info: CameraInfo) -> CameraDevice { QHYCamera(info) }
}

final class QHYCamera: CameraDevice, @unchecked Sendable {
    let info: CameraInfo
    private var lib: OpaquePointer?
    private var qid = ""
    private var h: UnsafeMutableRawPointer?
    private var roi = (x: 0, y: 0, w: 0, h: 0)
    private var bytes = 1
    private var live = false
    private var frame = [UInt8]()
    private var ranges: [CamControl: ControlRange] = [:]

    init(_ info: CameraInfo) {
        self.info = info
        if let (l, id) = QHYSDK.lib(for: info) { lib = l; qid = id }
    }

    private func handle() throws -> (OpaquePointer, UnsafeMutableRawPointer) {
        guard let lib else { throw CameraError(message: "\(info.name): its SDK is not loaded", kind: .notFound) }
        guard let h else { throw CameraError(message: "\(info.name) is not open", kind: .other) }
        return (lib, h)
    }

    func open() throws -> [CamControl: ControlRange] {
        guard let lib else { throw CameraError(message: "\(info.name): its SDK is not loaded", kind: .notFound) }
        var idBuf = Array(qid.utf8CString)
        guard let h = qhy_open(lib, &idBuf) else {
            throw CameraError(message: "Open \(info.name): not found or in use (close other QHY programs)", kind: .notFound)
        }
        self.h = h
        QHYSDK.lock.withLock { _ = QHYSDK.openIDs.insert(info.id) }
        try QHYSDK.check(qhy_stream_mode(lib, h, 1), "Live mode")
        try QHYSDK.check(qhy_init(lib, h), "Initialise \(info.name)")
        if info.bayer != nil { _ = qhy_debayer(lib, h, 0) }
        frame = [UInt8](repeating: 0, count: max(Int(qhy_mem_length(lib, h)), info.maxWidth * info.maxHeight * 2))
        var out: [CamControl: ControlRange] = [:]
        for (c, ctl) in [(CamControl.exposure, QHYSDK.Ctl.exposure), (.gain, .gain), (.offset, .offset)]
        where qhy_available(lib, h, ctl.rawValue) == QHY_SUCCESS {
            var mn = 0.0, mx = 0.0, st = 0.0
            guard qhy_min_max_step(lib, h, ctl.rawValue, &mn, &mx, &st) == QHY_SUCCESS, mx >= mn else { continue }
            let cur = qhy_get(lib, h, ctl.rawValue)
            let def = cur.isFinite && cur >= mn && cur <= mx ? cur : mn
            out[c] = ControlRange(min: Int(mn.rounded(.up)), max: Int(mx), def: Int(def), writable: true)
        }
        if qhy_available(lib, h, QHYSDK.Ctl.curTemp.rawValue) == QHY_SUCCESS {
            out[.temperature] = ControlRange(min: -600, max: 900, def: 200, writable: false)
        }
        ranges = out
        return out
    }

    func close() {
        guard let lib, let h else { return }
        if live { _ = qhy_stop_live(lib, h); live = false }
        _ = qhy_close(lib, h)
        self.h = nil
        QHYSDK.lock.withLock { _ = QHYSDK.openIDs.remove(info.id) }
    }

    func setControl(_ c: CamControl, _ value: Int) throws {
        let (lib, h) = try handle()
        let ctl: QHYSDK.Ctl
        switch c {
        case .exposure: ctl = .exposure
        case .gain: ctl = .gain
        case .offset: ctl = .offset
        default: return
        }
        try QHYSDK.check(qhy_set(lib, h, ctl.rawValue, Double(value)), "Set \(c)")
    }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        let (lib, h) = try handle()
        try QHYSDK.check(qhy_bin(lib, h, UInt32(bin), UInt32(bin)), "Binning \(bin)")
        try QHYSDK.check(qhy_bits(lib, h, raw16 ? 16 : 8), raw16 ? "16 bit" : "8 bit")
        bytes = raw16 ? 2 : 1
        roi = (0, 0, width, height)
        try QHYSDK.check(qhy_resolution(lib, h, 0, 0, UInt32(width), UInt32(height)), "Set ROI \(width) x \(height) bin \(bin)")
    }

    func setStart(x: Int, y: Int) throws {
        let (lib, h) = try handle()
        roi.x = x; roi.y = y
        let wasLive = live
        if wasLive { _ = qhy_stop_live(lib, h); live = false }
        try QHYSDK.check(qhy_resolution(lib, h, UInt32(x), UInt32(y), UInt32(roi.w), UInt32(roi.h)), "Move ROI")
        if wasLive { try startVideo() }
    }

    func startVideo() throws {
        let (lib, h) = try handle()
        try QHYSDK.check(qhy_begin_live(lib, h), "Start live video")
        live = true
    }

    func stopVideo() {
        guard let lib, let h, live else { return }
        _ = qhy_stop_live(lib, h)
        live = false
    }

    /// The SDK has no blocking read: poll until a frame comes or `waitMs` passes. Frames land in an SDK-sized
    /// buffer first (the SDK may write more than the ROI) and are copied out when their size matches.
    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let (lib, h) = try handle()
        let end = Date().addingTimeInterval(Double(waitMs) / 1000)
        repeat {
            var w: UInt32 = 0, ht: UInt32 = 0, bpp: UInt32 = 0, ch: UInt32 = 0
            let r = frame.withUnsafeMutableBufferPointer { qhy_live_frame(lib, h, &w, &ht, &bpp, &ch, $0.baseAddress) }
            if r == QHY_SUCCESS {
                let n = Int(w) * Int(ht) * max(1, Int(bpp) / 8) * max(1, Int(ch))
                guard n == size else {
                    throw CameraError(message: "QHY frame \(w) × \(ht) × \(bpp) bit, expected \(roi.w) × \(roi.h) × \(bytes * 8)", kind: .invalidValue)
                }
                frame.withUnsafeBytes { buffer.copyMemory(from: $0.baseAddress!, byteCount: n) }
                return true
            }
            usleep(1000)
        } while Date() < end
        return false
    }

    func temperature() -> Double? {
        guard let lib, let h, ranges[.temperature] != nil else { return nil }
        let t = qhy_get(lib, h, QHYSDK.Ctl.curTemp.rawValue)
        return t.isFinite ? t : nil
    }

    func droppedFrames() -> Int { 0 }
}
