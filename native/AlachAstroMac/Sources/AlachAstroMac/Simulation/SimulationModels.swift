import AppKit
import SwiftUI

// MARK: - service DTOs (docs/design/simulation.md, service/simulate_api.py)

struct SimFile: Decodable, Identifiable, Hashable {
    let path: String
    let name: String
    let measured: Bool
    let reason: String?
    var id: String { path }
}

struct SimMap: Decodable, Hashable {
    let path: String
    let kind: String
    let gapDays: Double?
    let system: String
    let processed: String?
    let ringMap: Bool
    enum CodingKeys: String, CodingKey {
        case path, kind, system, processed
        case gapDays = "gap_days", ringMap = "ring_map"
    }
}

struct SimAuto: Decodable, Hashable {
    let path: String?
    let kind: String
    let reason: String
}

/// A public reference map of the catalogue (downloaded only on request) or one the user added.
struct SimRefMap: Decodable, Hashable {
    let id: String
    let title: String
    let source: String
    let credit: String
    let licence: String
    let size: Int?
    let available: Bool
    let reason: String
    let installed: Bool
    let ok: Bool
}

struct SimSources: Decodable {
    let image: String
    let measured: Bool
    let error: String?
    let planet: String?
    let time: String?
    let maps: [SimMap]
    let auto: SimAuto?
    let ringMap: Bool
    let measurement: JSONValue?
    let refmaps: [SimRefMap]?
    enum CodingKeys: String, CodingKey {
        case image, measured, error, planet, time, maps, auto, measurement, refmaps
        case ringMap = "ring_map"
    }
}

struct SimMoonMark: Decodable, Hashable {
    let name: String
    let x: Double
    let y: Double
    let r: Double
    let front: Bool?
}

struct SimOutlines: Decodable {
    let limb: [[[Double]]]
    let terminator: [[[Double]]]
    let graticule: [[[Double]]]
    let cm: [[[Double]]]
    let lon0: [[[Double]]]?
    let ringEdges: [[[Double]]]
    let ringShadow: [[[Double]]]
    let moons: [SimMoonMark]
    let shadows: [SimMoonMark]
    enum CodingKeys: String, CodingKey {
        case limb, terminator, graticule, cm, lon0, moons, shadows
        case ringEdges = "ring_edges", ringShadow = "ring_shadow"
    }
}

struct SimReply: Decodable {
    let cacheKey: String
    let image: String
    let imagePng: String
    let simPng: String
    let width: Int
    let height: Int
    let outlines: SimOutlines
    let facts: [String: JSONValue]
    let match: Double?
    let warnings: [String]
    let cached: Bool
    enum CodingKeys: String, CodingKey {
        case image, width, height, outlines, facts, match, warnings, cached
        case cacheKey = "cache_key", imagePng = "image_png", simPng = "sim_png"
    }
}

/// One shown simulation: the reply and its two pictures (decoded once).
struct SimShown {
    let reply: SimReply
    let image: NSImage
    let sim: NSImage
}

// MARK: - a moment with no image (Ephemeris E2, POST /api/simulate/moment)

/// The planet at a moment: Ephemeris' disc and the Simulation tab's "Moment" source.
struct SimMoment: Equatable {
    let planet: String
    let time: String          // ISO UTC
    let orientation: String   // axis | sky | camera

    /// "Jupiter · 2026-01-18 20:47 UT · axis up"
    var title: String {
        let t = String(time.prefix(16)).replacingOccurrences(of: "T", with: " ")
        let o = orientation == "axis" ? "axis up" : orientation == "sky" ? "north up" : "as the camera"
        return "\(planet.capitalized) · \(t) UT · \(o)"
    }
}

/// A named feature on the moment's disc: a point (Olympus Mons, GRS), a region, a band on the
/// central meridian (NEB) or a pole.
struct DiscFeature: Decodable, Hashable {
    let name: String
    let x: Double
    let y: Double
    let kind: String
}

struct SimMomentReply: Decodable {
    let cacheKey: String
    let planet: String
    let time: String
    let orientation: String
    let simPng: String
    let width: Int
    let height: Int
    let outlines: SimOutlines
    let facts: [String: JSONValue]
    let warnings: [String]
    let measurement: JSONValue?
    let maps: [SimMap]
    let auto: SimAuto?
    let ringMap: Bool
    let refmaps: [SimRefMap]?
    let cached: Bool
    let features: [DiscFeature]?   // named features on the visible face (picture px)
    let globe: LiveGlobe?          // the app's live stand-in while zooming / moving the moment
    let moonTrack: MoonTrack?      // moons and shadows every 15 min, 12 h either side (picture px)
    let overlays: DiscOverlays?    // axis, grid labels, orbits (picture px)
    enum CodingKeys: String, CodingKey {
        case planet, time, orientation, width, height, outlines, facts, warnings, measurement, maps, auto, refmaps, cached
        case features, globe, overlays, moonTrack = "moon_track"
        case cacheKey = "cache_key", simPng = "sim_png", ringMap = "ring_map"
    }

    /// The image tab's reply and sources, so the stage, outlines and inspector need no second path.
    var asReply: SimReply {
        SimReply(cacheKey: cacheKey, image: "", imagePng: simPng, simPng: simPng, width: width, height: height,
                 outlines: outlines, facts: facts, match: nil, warnings: warnings, cached: cached)
    }
    var asSources: SimSources {
        SimSources(image: "", measured: true, error: nil, planet: planet, time: time, maps: maps, auto: auto,
                   ringMap: ringMap, measurement: measurement, refmaps: refmaps)
    }
}
