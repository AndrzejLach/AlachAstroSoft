import Foundation

/// Mirrors `derot.service.api` JSON (snake_case keys are decoded via `convertFromSnakeCase`).
struct SessionInfo: Decodable {
    let folder: String
    let frames: [FrameRow]
}

struct FrameRow: Decodable, Identifiable, Hashable {
    let name: String
    let path: String
    let raw: String?
    let conv: String?
    let paired: Bool
    let status: String
    let quality: Double?
    let target: String?
    let time: String?
    var id: String { path }

    /// "20:46:54" from "2026-11-08T20:46:54"
    var clock: String { time.map { String($0.suffix(8)) } ?? "—" }
}

struct FrameDetail: Decodable {
    let path: String
    let name: String
    let width: Int
    let height: Int
    let dtype: String
    let measurement: MeasurementInfo?
    let overlay: Overlay?
}

struct MeasurementInfo: Decodable {
    let target: String
    let time: String
    let timeSource: String
    let centerX: Double
    let centerY: Double
    let eqRadiusPx: Double
    let rotationDeg: Double
    let mirrored: Bool
    let method: String
    let quality: Double?
    let needsReview: Bool
    let ephemeris: Ephemeris?
}

struct Ephemeris: Decodable {
    let cm: [String: Double]?
    let de: Double?
    let ds: Double?
    let eqDiameterArcsec: Double?
    let phaseDeg: Double?
}

struct Overlay: Decodable {
    let limb: [[Double]]
    let equator: [[Double]]
    let meridian: [[Double]]
    let rings: [Ring]
    let moons: [Moon]

    struct Ring: Decodable { let name: String; let points: [[Double]] }
    struct Moon: Decodable, Identifiable { let name: String; let x: Double; let y: Double; var id: String { name } }
}
