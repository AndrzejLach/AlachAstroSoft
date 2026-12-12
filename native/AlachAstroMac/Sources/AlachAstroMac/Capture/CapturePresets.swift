import AppKit
import SwiftUI

enum RoiPreset: String, CaseIterable, Identifiable {
    case r320, r480, r640, r800, full, custom
    var id: String { rawValue }
    var label: String {
        switch self {
        case .r320: "320 × 320"
        case .r480: "480 × 480"
        case .r640: "640 × 640"
        case .r800: "800 × 800"
        case .full: "Full sensor"
        case .custom: "Custom"
        }
    }
    func size(_ info: CameraInfo?) -> (Int, Int) {
        switch self {
        case .r320: (320, 320)
        case .r480: (480, 480)
        case .r640: (640, 640)
        case .r800: (800, 800)
        case .full, .custom: (info?.maxWidth ?? 1936, info?.maxHeight ?? 1096)
        }
    }
    static func of(_ s: CameraSettings, _ info: CameraInfo?) -> RoiPreset {
        allCases.first { $0 != .custom && $0.size(info) == (s.width, s.height) } ?? .custom
    }
}

/// Settings remembered per target (the last ones recorded with).
struct CapturePreset: Codable, Equatable, Sendable {
    var exposureUs: Int
    var gain: Int
    var width: Int
    var height: Int
    var raw16: Bool
    var limitKind: String
    var limitFrames: Int
    var limitSeconds: Double

    /// Per camera model like CameraSettings ("capturePresets.<vendor>/<model>"; the plain key is from before 9a).
    static let key = "capturePresets"
    /// Starting points for a 0.16″/px colour setup (owner's logs for Saturn); changed by recording.
    static let defaults: [String: CapturePreset] = [
        "Saturn": .init(exposureUs: 20_000, gain: 300, width: 480, height: 480, raw16: false, limitKind: "frames", limitFrames: 5000, limitSeconds: 120),
        "Jupiter": .init(exposureUs: 8000, gain: 275, width: 480, height: 480, raw16: false, limitKind: "seconds", limitFrames: 10000, limitSeconds: 90),
        "Mars": .init(exposureUs: 5000, gain: 250, width: 320, height: 320, raw16: false, limitKind: "seconds", limitFrames: 10000, limitSeconds: 120),
        "Venus": .init(exposureUs: 2000, gain: 150, width: 320, height: 320, raw16: false, limitKind: "frames", limitFrames: 5000, limitSeconds: 60),
        "Mercury": .init(exposureUs: 3000, gain: 200, width: 320, height: 320, raw16: false, limitKind: "frames", limitFrames: 5000, limitSeconds: 60),
        "Uranus": .init(exposureUs: 30_000, gain: 400, width: 320, height: 320, raw16: false, limitKind: "seconds", limitFrames: 5000, limitSeconds: 180),
        "Neptune": .init(exposureUs: 40_000, gain: 420, width: 320, height: 320, raw16: false, limitKind: "seconds", limitFrames: 5000, limitSeconds: 180),
        "Moon": .init(exposureUs: 2000, gain: 100, width: 1936, height: 1096, raw16: false, limitKind: "frames", limitFrames: 2000, limitSeconds: 30),
    ]
    static func storageKey(_ cameraKey: String?) -> String { cameraKey.map { key + "." + $0 } ?? key }
    static func load(for info: CameraInfo? = nil) -> [String: CapturePreset] {
        let ud = UserDefaults.standard
        var data = ud.data(forKey: storageKey(info?.settingsKey))
        if data == nil, let info, info.vendor == .zwo || info.simulated { data = ud.data(forKey: key) }
        guard let d = data, let p = try? JSONDecoder().decode([String: CapturePreset].self, from: d) else { return [:] }
        return p
    }
    static func save(_ p: [String: CapturePreset], for cameraKey: String? = nil) {
        UserDefaults.standard.set(try? JSONEncoder().encode(p), forKey: storageKey(cameraKey))
    }
}
