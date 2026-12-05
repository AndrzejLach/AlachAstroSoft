import Foundation

/// Phase 8a / 9a: every camera (vendor SDKs, the simulator) behind one vendor-neutral protocol, so the
/// Capture tab, Collimate's camera source and the self-test all run the same code. Each SDK family is
/// a `CameraDriver` (ZWO.swift, SimCamera.swift); `CameraRegistry` merges what they find.
/// Designs: docs/design/capture.md, docs/design/cameras.md.

enum CameraVendor: String, CaseIterable, Codable, Sendable {
    case zwo, playerOne = "playerone", qhy, touptek, svbony, simulator = "sim"
    var displayName: String {
        switch self {
        case .zwo: "ZWO"
        case .playerOne: "Player One"
        case .qhy: "QHY"
        case .touptek: "ToupTek"
        case .svbony: "SVBONY"
        case .simulator: "Simulator"
        }
    }
}

/// Alignment the camera accepts for a region of interest (pixels on the binned sensor).
struct RoiRule: Hashable, Sendable {
    var width = 8
    var height = 2
    var x = 2
    var y = 2
    var minSize = 64
}

struct CameraInfo: Identifiable, Hashable, Sendable {
    let id: String            // "<vendor>:<camera id>", e.g. "zwo:0", "sim:planet"
    let vendor: CameraVendor
    let model: String         // "ASI462MC": settings and presets are kept per vendor + model
    let name: String          // shown in menus
    let maxWidth: Int
    let maxHeight: Int
    let bayer: String?        // "RGGB" ... ; nil = mono
    let pixelUm: Double
    let bitDepth: Int
    let bins: [Int]
    let usb3: Bool
    let raw16: Bool
    var cooler = false
    var roiRule = RoiRule()

    var simulated: Bool { vendor == .simulator }
    var settingsKey: String { vendor.rawValue + "/" + model }
}

/// Our control names; each driver maps them to its SDK's controls and lists only those the camera has.
/// Units: exposure in microseconds, temperature in tenths of a degree C (read-only), flip 0-3 (none, horizontal,
/// vertical, both); the rest in the camera's own units.
enum CamControl: String, CaseIterable, Sendable {
    case gain, exposure, gamma, wbR, wbB, offset, bandwidth, temperature, flip, highSpeed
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

    /// Saved per camera model ("captureSettings.<vendor>/<model>"). The plain key is from before 9a (one ZWO
    /// camera); ZWO cameras and the simulator start from it.
    static let key = "captureSettings"
    static func storageKey(_ cameraKey: String?) -> String { cameraKey.map { key + "." + $0 } ?? key }

    static func load(for info: CameraInfo? = nil) -> CameraSettings {
        let ud = UserDefaults.standard
        var data = ud.data(forKey: storageKey(info?.settingsKey))
        if data == nil, let info, info.vendor == .zwo || info.simulated { data = ud.data(forKey: key) }
        guard let d = data, let s = try? JSONDecoder().decode(CameraSettings.self, from: d) else { return CameraSettings() }
        return s
    }
    func save(for cameraKey: String? = nil) {
        UserDefaults.standard.set(try? JSONEncoder().encode(self), forKey: Self.storageKey(cameraKey))
    }

    var bytesPerPixel: Int { raw16 ? 2 : 1 }

    /// ROI the camera accepts (its `RoiRule`), inside the (binned) sensor.
    func roi(for info: CameraInfo) -> (w: Int, h: Int, x: Int, y: Int) {
        let r = info.roiRule
        let sw = info.maxWidth / bin, sh = info.maxHeight / bin
        let w = min(sw / r.width * r.width, max(r.minSize, min(sw, width) / r.width * r.width))
        let h = min(sh / r.height * r.height, max(r.minSize, min(sh, height) / r.height * r.height))
        let x = min(max(0, Int((centerX * Double(sw)).rounded()) - w / 2), sw - w) / r.x * r.x
        let y = min(max(0, Int((centerY * Double(sh)).rounded()) - h / 2), sh - h) / r.y * r.y
        return (w, h, x, y)
    }
}

struct CameraError: LocalizedError {
    enum Kind: Sendable { case notFound, busy, timeout, invalidValue, disconnected, sdk, other }
    let message: String
    var kind: Kind = .other
    var errorDescription: String? { message }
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


/// One SDK family. `load` is cheap after the first call; a missing SDK just means no cameras.
protocol CameraDriver: Sendable {
    var vendor: CameraVendor { get }
    /// nil when the SDK is ready, else why not ("not installed", "cannot load ...").
    func load() -> String?
    var sdkVersion: String { get }
    func cameras() -> [CameraInfo]
    func device(_ info: CameraInfo) -> CameraDevice
}

struct SDKStatus: Sendable {
    let vendor: CameraVendor
    let version: String
    let error: String?
    var note: String { error ?? "\(vendor.displayName) SDK \(version)" }
}

/// Every driver the app knows, in menu order (real cameras first, the simulator last).
enum CameraRegistry {
    static let drivers: [any CameraDriver] = [ZWODriver(), ToupTekDriver(), PlayerOneDriver(), QHYDriver(), SVBonyDriver(), SimDriver()]

    static func driver(_ vendor: CameraVendor) -> (any CameraDriver)? { drivers.first { $0.vendor == vendor } }

    /// Loads every SDK and lists the cameras on USB plus the simulated ones. Blocking (SDK calls).
    static func discover() -> (cameras: [CameraInfo], sdks: [SDKStatus]) {
        var cams: [CameraInfo] = [], sdks: [SDKStatus] = []
        for d in drivers {
            let err = d.load()
            if d.vendor != .simulator { sdks.append(SDKStatus(vendor: d.vendor, version: err == nil ? d.sdkVersion : "", error: err)) }
            if err == nil { cams += d.cameras() }
        }
        return (cams, sdks)
    }

    static func device(_ info: CameraInfo) throws -> CameraDevice {
        guard let d = driver(info.vendor) else { throw CameraError(message: "No driver for \(info.vendor.displayName) cameras", kind: .notFound) }
        return d.device(info)
    }

    static func sdkVersion(_ vendor: CameraVendor) -> String { driver(vendor).map { $0.load() == nil ? $0.sdkVersion : "" } ?? "" }
}
