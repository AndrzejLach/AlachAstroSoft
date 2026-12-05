import CToupcam
import Foundation

/// Phase 9c: the ToupTek camera family. ToupTek, Altair, Omegon, OGMA, StarShootG, Mallincam and nncam ship
/// the same SDK under their own library and symbol prefix, and each library opens its own brand's cameras;
/// one driver loads every brand library it finds (CToupcam shim) and lists their cameras together.
/// Raw Bayer/mono frames only (RAW mode, no SDK colour processing), 8 or 16 bit (MSB-aligned like ZWO's RAW16).

struct ToupTekBrand: Sendable {
    let brand: String      // shown in menus: "Altair"
    let lib: String        // "libaltaircam"
    let prefix: String     // "Altaircam"
}

enum ToupTekSDK {
    /// Specific brands before ToupTek's own library, so a camera listed twice keeps its brand.
    static let brands = [
        ToupTekBrand(brand: "Altair", lib: "libaltaircam", prefix: "Altaircam"),
        ToupTekBrand(brand: "Omegon", lib: "libomegonprocam", prefix: "Omegonprocam"),
        ToupTekBrand(brand: "OGMA", lib: "libogmacam", prefix: "Ogmacam"),
        ToupTekBrand(brand: "StarShootG", lib: "libstarshootg", prefix: "Starshootg"),
        ToupTekBrand(brand: "Mallincam", lib: "libmallincam", prefix: "Mallincam"),
        ToupTekBrand(brand: "nncam", lib: "libnncam", prefix: "Nncam"),
        ToupTekBrand(brand: "ToupTek", lib: "libtoupcam", prefix: "Toupcam"),
    ]

    struct Loaded: @unchecked Sendable {
        let brand: ToupTekBrand
        let lib: OpaquePointer
    }

    nonisolated(unsafe) private static var libs: [Loaded] = []
    nonisolated(unsafe) private static var loadError: String?
    nonisolated(unsafe) private static var tried = false
    private static let lock = NSLock()
    /// The brand SDKs schedule USB/HID hot-plug watching on the run loop of the thread that first calls Enum/Open.
    /// From a worker thread that run loop dies with the thread and a later call crashed in Altaircam_EnumV2
    /// (IOHIDManager adding a source to it), so enumerate, open and close always run on the main thread.
    static func onMain<T>(_ f: () -> T) -> T { Thread.isMainThread ? f() : DispatchQueue.main.sync(execute: f) }

    /// App bundle (Contents/Frameworks), then $DEROT_TOUPTEK_SDK (a folder), then the repo's native/vendor/touptek.
    static func path(_ lib: String) -> String? {
        var dirs: [String] = []
        if let fw = Bundle.main.privateFrameworksPath { dirs.append(fw) }
        if let e = ProcessInfo.processInfo.environment["DEROT_TOUPTEK_SDK"] { dirs.append(e) }
        if let repo = ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String {
            dirs.append(repo + "/native/vendor/touptek")
        }
        return dirs.map { "\($0)/\(lib).dylib" }.first { FileManager.default.fileExists(atPath: $0) }
    }

    /// Loads every brand library present (plus $DEROT_TOUPTEK_FAKE, the test SDK); nil when at least one loaded.
    @discardableResult static func load() -> String? {
        lock.withLock {
            if tried { return loadError }
            tried = true
            var found: [(ToupTekBrand, String)] = brands.compactMap { b in path(b.lib).map { (b, $0) } }
            if let fake = ProcessInfo.processInfo.environment["DEROT_TOUPTEK_FAKE"] {
                found.insert((ToupTekBrand(brand: "Fake", lib: "libfaketoupcam", prefix: "Toupcam"), fake), at: 0)
            }
            var errors: [String] = []
            for (b, p) in found {
                var buf = [CChar](repeating: 0, count: 512)
                if let l = tp_load(p, b.prefix, &buf, Int32(buf.count)) {
                    libs.append(Loaded(brand: b, lib: l))
                } else {
                    errors.append("\(b.brand): " + String(decoding: buf.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
                }
            }
            if libs.isEmpty {
                loadError = found.isEmpty ? "ToupTek-family SDK not installed (run: uv run python scripts/camera_sdks.py fetch touptek)"
                                          : "Cannot load the ToupTek-family SDK: " + errors.joined(separator: "; ")
            }
            return loadError
        }
    }

    static var loaded: [Loaded] { lock.withLock { libs } }

    static var version: String {
        let libs = loaded
        guard load() == nil, let l = libs.first(where: { $0.brand.brand != "Fake" }) ?? libs.first, let v = tp_version(l.lib) else { return "" }
        return String(cString: v)
    }

    static func cameras() -> [CameraInfo] {
        guard load() == nil else { return [] }
        var out: [CameraInfo] = [], seen = Set<String>()
        for l in loaded {
            var arr = [tp_device](repeating: tp_device(), count: Int(TP_MAX))
            let n = onMain { Int(tp_enum(l.lib, &arr)) }
            for d in arr.prefix(n) {
                let sdkID = cString(d.id), display = cString(d.displayname)
                guard !sdkID.isEmpty, seen.insert(sdkID).inserted, let m = d.model?.pointee else { continue }
                let model = m.name.map { String(cString: $0) } ?? display
                let flag = m.flag
                let res = m.res.0
                let raw16 = flag & (0x1000 | 0x2000 | 0x4000 | 0x8000) != 0     // RAW10/12/14/16
                let bits = flag & 0x8000 != 0 ? 16 : flag & 0x4000 != 0 ? 14 : flag & 0x2000 != 0 ? 12 : flag & 0x1000 != 0 ? 10 : 8
                out.append(CameraInfo(
                    id: "touptek:\(l.brand.brand):\(sdkID)", vendor: .touptek, model: model,
                    name: display.lowercased().hasPrefix(l.brand.brand.lowercased()) ? display : "\(l.brand.brand) \(display)",
                    maxWidth: Int(res.width), maxHeight: Int(res.height),
                    bayer: flag & 0x10 != 0 ? nil : "RGGB",      // the real pattern is read when the camera opens
                    pixelUm: (Double(m.xpixsz) * 1000).rounded() / 1000, bitDepth: bits, bins: [1, 2, 3, 4],
                    usb3: flag & 0x40 != 0, raw16: raw16, cooler: flag & 0x80 != 0,
                    roiRule: RoiRule(width: 2, height: 2, x: 2, y: 2, minSize: 64)))
            }
        }
        return out
    }

    static func lib(for info: CameraInfo) -> (OpaquePointer, String)? {
        let parts = info.id.split(separator: ":", maxSplits: 2).map(String.init)
        guard parts.count == 3, let l = loaded.first(where: { $0.brand.brand == parts[1] }) else { return nil }
        return (l.lib, parts[2])
    }

    static func cString<T>(_ tuple: T) -> String {
        withUnsafeBytes(of: tuple) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    }

    /// HRESULT -> message and kind (toupcam.h).
    static func error(_ r: Int32, _ what: String) -> CameraError {
        let (name, kind): (String, CameraError.Kind) = switch UInt32(bitPattern: r) {
        case 0x8000_FFFF: ("not possible now (stop the camera first)", .invalidValue)
        case 0x8000_4001: ("not supported by this camera", .invalidValue)
        case 0x8007_0057: ("invalid value", .invalidValue)
        case 0x8007_0005: ("permission denied", .busy)
        case 0x8007_00AA: ("camera busy (another program may be using it)", .busy)
        case 0x8007_001F: ("device not functioning (cable, port or power)", .disconnected)
        case 0x8001_011F: ("timeout", .timeout)
        case 0x8001_010E: ("wrong thread", .sdk)
        default: (String(format: "error 0x%08x", UInt32(bitPattern: r)), .sdk)
        }
        return CameraError(message: "\(what): \(name)", kind: kind)
    }

    static func check(_ r: Int32, _ what: String) throws { if r < 0 { throw error(r, what) } }
}

struct ToupTekDriver: CameraDriver {
    var vendor: CameraVendor { .touptek }
    func load() -> String? { ToupTekSDK.load() }
    var sdkVersion: String { ToupTekSDK.version }
    func cameras() -> [CameraInfo] { ToupTekSDK.cameras() }
    func device(_ info: CameraInfo) -> CameraDevice { ToupTekCamera(info) }
}

final class ToupTekCamera: CameraDevice, @unchecked Sendable {
    private(set) var info: CameraInfo
    private var cam: OpaquePointer?
    private let lock = NSLock()
    private var w = 0, h = 0, bin = 1, raw16 = false, maxBits = 8, msbShift = 0
    private var x = 0, y = 0
    private var lastSeq: UInt32?
    private var dropped = 0
    private var scratch: UnsafeMutableRawPointer?
    private var scratchSize = 0
    private var flags: UInt64 = 0

    // toupcam.h option numbers
    private enum Opt: UInt32 {
        case raw = 0x04, bitDepth = 0x06, trigger = 0x0b, blackLevel = 0x15, binning = 0x17, bandwidth = 0x2e, zeroPadding = 0x78
    }

    init(_ info: CameraInfo) { self.info = info }
    deinit { scratch?.deallocate() }

    private func c() throws -> OpaquePointer {
        guard let cam else { throw CameraError(message: "\(info.name) is not open", kind: .other) }
        return cam
    }

    func open() throws -> [CamControl: ControlRange] {
        guard let (lib, sdkID) = ToupTekSDK.lib(for: info) else {
            throw CameraError(message: "\(info.name): its SDK is not loaded", kind: .notFound)
        }
        guard let cam = ToupTekSDK.onMain({ tp_open(lib, sdkID) }) else {
            throw CameraError(message: "Open \(info.name): not available (unplugged, or the vendor's program holds it)", kind: .busy)
        }
        self.cam = cam
        try ToupTekSDK.check(tp_put_option(cam, Opt.raw.rawValue, 1), "RAW mode")
        _ = tp_put_option(cam, Opt.trigger.rawValue, 0)          // video
        _ = tp_put_auto_expo(cam, 0)
        try ToupTekSDK.check(tp_put_esize(cam, 0), "Full resolution")
        maxBits = max(8, Int(tp_max_bitdepth(cam)))
        msbShift = tp_put_option(cam, Opt.zeroPadding.rawValue, 1) >= 0 ? 0 : 16 - maxBits   // MSB-aligned 16-bit
        var fourcc: UInt32 = 0, bpp: UInt32 = 0
        if info.bayer != nil, tp_raw_format(cam, &fourcc, &bpp) >= 0 {
            let s = String(decoding: withUnsafeBytes(of: fourcc.littleEndian) { Array($0) }, as: UTF8.self)
            if ["RGGB", "BGGR", "GRBG", "GBRG"].contains(s) { info = info.with(bayer: s) }
        }
        info = info.with(bitDepth: maxBits)

        var out: [CamControl: ControlRange] = [:]
        var emn: UInt32 = 0, emx: UInt32 = 0, edf: UInt32 = 0
        if tp_expo_time_range(cam, &emn, &emx, &edf) >= 0 {
            out[.exposure] = ControlRange(min: Int(emn), max: Int(emx), def: Int(edf), writable: true)
        }
        var gmn: UInt16 = 0, gmx: UInt16 = 0, gdf: UInt16 = 0
        if tp_gain_range(cam, &gmn, &gmx, &gdf) >= 0 {
            out[.gain] = ControlRange(min: Int(gmn), max: Int(gmx), def: Int(gdf), writable: true)
        }
        out[.offset] = ControlRange(min: 0, max: 31, def: 0, writable: true)       // 8-bit units, scaled in 16-bit mode
        out[.flip] = ControlRange(min: 0, max: 3, def: 0, writable: true)
        var bw: Int32 = 0
        if tp_get_option(cam, Opt.bandwidth.rawValue, &bw) >= 0 {
            out[.bandwidth] = ControlRange(min: 1, max: 100, def: 100, writable: true)
        }
        var t: Int16 = 0
        if tp_get_temperature(cam, &t) >= 0 { out[.temperature] = ControlRange(min: -500, max: 1000, def: Int(t), writable: false) }
        scratchSize = info.maxWidth * info.maxHeight * 2
        scratch = UnsafeMutableRawPointer.allocate(byteCount: scratchSize, alignment: 64)
        return out
    }

    func close() {
        guard let cam else { return }
        _ = tp_stop(cam)
        ToupTekSDK.onMain { tp_close(cam) }
        self.cam = nil
    }

    private var offset8 = 0

    func setControl(_ ctl: CamControl, _ value: Int) throws {
        let cam = try c()
        switch ctl {
        case .exposure: try ToupTekSDK.check(tp_put_expo_time(cam, UInt32(max(1, value))), "Set exposure")
        case .gain: try ToupTekSDK.check(tp_put_gain(cam, UInt16(clamping: value)), "Set gain")
        case .offset:
            offset8 = value
            try ToupTekSDK.check(tp_put_option(cam, Opt.blackLevel.rawValue, Int32(blackLevel())), "Set offset")
        case .flip:
            try ToupTekSDK.check(tp_put_hflip(cam, value & 1 != 0 ? 1 : 0), "Flip")
            try ToupTekSDK.check(tp_put_vflip(cam, value & 2 != 0 ? 1 : 0), "Flip")
        case .bandwidth: try ToupTekSDK.check(tp_put_option(cam, Opt.bandwidth.rawValue, Int32(min(max(value, 1), 100))), "USB bandwidth")
        default: break
        }
    }

    /// The black level is in units of the current bit depth (31 max at 8 bit).
    private func blackLevel() -> Int { raw16 ? offset8 << (maxBits - 8) : offset8 }

    func setFormat(width: Int, height: Int, bin: Int, raw16: Bool) throws {
        let cam = try c()
        try ToupTekSDK.check(tp_put_option(cam, Opt.bitDepth.rawValue, raw16 ? 1 : 0), "Bit depth")
        try ToupTekSDK.check(tp_put_option(cam, Opt.binning.rawValue, bin > 1 ? Int32(0x80 | bin) : 1), "Binning \(bin)")
        lock.withLock { w = width; h = height; self.bin = bin; self.raw16 = raw16 }
        _ = tp_put_option(cam, Opt.blackLevel.rawValue, Int32(blackLevel()))
        try applyRoi(cam)
    }

    func setStart(x: Int, y: Int) throws {
        lock.withLock { self.x = x; self.y = y }
        try applyRoi(try c())
    }

    /// ROI on the full-resolution sensor; binning applies after it.
    private func applyRoi(_ cam: OpaquePointer) throws {
        let (x, y, w, h, b) = lock.withLock { (self.x, self.y, self.w, self.h, bin) }
        guard w > 0, h > 0 else { return }
        let ux = UInt32(x * b) / 2 * 2, uy = UInt32(y * b) / 2 * 2
        try ToupTekSDK.check(tp_put_roi(cam, ux, uy, UInt32(w * b) / 2 * 2, UInt32(h * b) / 2 * 2), "Set ROI \(w) x \(h) bin \(b)")
    }

    func startVideo() throws {
        let cam = try c()
        lock.withLock { lastSeq = nil }
        try ToupTekSDK.check(tp_start(cam), "Start video")
    }

    func stopVideo() { if let cam { _ = tp_stop(cam) } }

    func read(into buffer: UnsafeMutableRawPointer, size: Int, waitMs: Int) throws -> Bool {
        let cam = try c()
        guard let scratch else { return false }
        var fi = tp_frameinfo()
        let r = tp_wait(cam, UInt32(max(1, waitMs)), scratch, &fi)
        switch r {
        case 0: break
        case 1: return false
        case 2: throw CameraError(message: "\(info.name) stopped sending frames (disconnected?)", kind: .disconnected)
        default: throw ToupTekSDK.error(r, "Read frame")
        }
        let (w, h, raw16, shift) = lock.withLock { (self.w, self.h, self.raw16, self.raw16 ? msbShift : 0) }
        let bytes = w * h * (raw16 ? 2 : 1)
        // a frame from before a format change: drop it rather than mis-read it
        guard Int(fi.width) == w, Int(fi.height) == h, bytes <= size, bytes <= scratchSize else { return false }
        lock.withLock {
            if let last = lastSeq, fi.seq > last + 1 { dropped += Int(fi.seq - last - 1) }
            lastSeq = fi.seq
        }
        if shift > 0 {
            let src = scratch.assumingMemoryBound(to: UInt16.self), dst = buffer.assumingMemoryBound(to: UInt16.self)
            for i in 0..<(w * h) { dst[i] = src[i] << UInt16(shift) }
        } else {
            memcpy(buffer, scratch, bytes)
        }
        return true
    }

    func temperature() -> Double? {
        guard let cam else { return nil }
        var t: Int16 = 0
        return tp_get_temperature(cam, &t) >= 0 ? Double(t) / 10 : nil
    }

    func droppedFrames() -> Int { lock.withLock { dropped } }
}

extension CameraInfo {
    func with(bayer: String? = nil, bitDepth: Int? = nil) -> CameraInfo {
        CameraInfo(id: id, vendor: vendor, model: model, name: name, maxWidth: maxWidth, maxHeight: maxHeight,
                   bayer: bayer ?? self.bayer, pixelUm: pixelUm, bitDepth: bitDepth ?? self.bitDepth, bins: bins,
                   usb3: usb3, raw16: raw16, cooler: cooler, roiRule: roiRule)
    }
}
