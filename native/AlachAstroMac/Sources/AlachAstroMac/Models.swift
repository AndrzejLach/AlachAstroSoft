import Foundation

/// Any JSON value (used to carry the sidecar dict back to the service untouched).
enum JSONValue: Codable, Sendable, Equatable {
    case null, bool(Bool), number(Double), string(String), array([JSONValue]), object([String: JSONValue])

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([JSONValue].self) { self = .array(a) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let b): try c.encode(b)
        case .number(let n): try c.encode(n)
        case .string(let s): try c.encode(s)
        case .array(let a): try c.encode(a)
        case .object(let o): try c.encode(o)
        }
    }
}

/// Mirrors `derot.service.api` JSON (decoded with `convertFromSnakeCase`).
struct SessionInfo: Decodable { let folder: String; let frames: [FrameRow] }

struct FrameRow: Decodable, Identifiable, Hashable, Sendable {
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
    var clock: String { time.map { String($0.suffix(8)) } ?? "—" }
}

/// The editable part of a measurement (what the outline editor changes).
struct Outline: Codable, Equatable, Sendable {
    var centerX: Double
    var centerY: Double
    var eqRadiusPx: Double
    var rotationDeg: Double
    var mirrored: Bool

    /// Snake-case dict for the service's `edits`.
    var edits: JSONValue {
        .object(["center_x": .number(centerX), "center_y": .number(centerY),
                 "eq_radius_px": .number(eqRadiusPx), "rotation_deg": .number(rotationDeg),
                 "mirrored": .bool(mirrored)])
    }
}

struct MeasurementInfo: Decodable, Sendable {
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

    var outline: Outline { .init(centerX: centerX, centerY: centerY, eqRadiusPx: eqRadiusPx,
                                 rotationDeg: rotationDeg, mirrored: mirrored) }
}

struct Ephemeris: Decodable, Sendable {
    let cm: [String: Double]?
    let de: Double?
    let ds: Double?
    let eqDiameterArcsec: Double?
    let phaseDeg: Double?
}

struct Overlay: Decodable, Sendable {
    let limb: [[Double]]
    let equator: [[Double]]
    let meridian: [[Double]]
    let rings: [Ring]
    let moons: [Moon]
    let `for`: Outline

    struct Ring: Decodable, Sendable { let name: String; let points: [[Double]] }
    struct Moon: Decodable, Sendable { let name: String; let x: Double; let y: Double }
}

/// `measurement` + `overlay` (+ the raw `sidecar`, decoded separately without key conversion).
struct Payload: Sendable {
    var measurement: MeasurementInfo?
    var overlay: Overlay?
    var sidecar: JSONValue?
}

struct FrameDetail: Sendable {
    let path: String
    let name: String
    let width: Int
    let height: Int
    let dtype: String
    var payload: Payload
}

struct JobEvent: Decodable, Sendable {
    let seq: Int
    let kind: String
    let text: String?
    let fraction: Double?
    let result: JobResult?
    var terminal: Bool { ["done", "error", "cancelled"].contains(kind) }
}

struct JobResult: Decodable, Sendable {
    let measured: Int?
    let flagged: Int?
    let failed: [String: String]?
    let pxPerArcsec: Double?
    let orientation: String?
}

struct JobInfo: Decodable, Sendable { let id: String; let kind: String; let state: String }
