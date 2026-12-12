import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

// MARK: - model (mirrors derot.service.collimate_api, snake case converted)

struct CollAverage: Decodable, Hashable, Sendable {
    let offX: Double; let offY: Double; let magnitude: Double; let se: Double?
    let n: Int; let rejected: Int; let radius: Double; let obstruction: Double
}

struct CollReading: Decodable, Hashable, Sendable {
    let ok: Bool; let error: String; let warnings: [String]
    let width: Int; let height: Int
    let cx: Double; let cy: Double; let radius: Double
    let sx: Double; let sy: Double; let shadowRadius: Double; let obstruction: Double
    let offX: Double; let offY: Double; let magnitude: Double
    let holeDepth: Double; let peakLevel: Double?; let saturated: Double; let snr: Double
    let starOffset: Double; let source: String
    /// Part of the frame searched for the star [x, y, w, h] (a captured window's preview); empty = all.
    let area: [Int]?
}

struct CollTurn: Decodable, Hashable, Sendable {
    let screw: String; let turns: Double; let sixteenths: Int; let degrees: Double
    let direction: String; let label: String; let first: Bool
}

struct CollAdvice: Decodable, Hashable, Sendable { let turns: [CollTurn]; let collimated: Bool; let reason: String }
struct CollResponse: Decodable, Hashable, Sendable {
    let gain: Double; let rotationDeg: Double; let mirrored: Bool; let residual: Double; let parityRatio: Double; let steps: Int
}
struct CollSegment: Decodable, Hashable, Sendable {
    let turns: [Double]; let kind: String; let started: Double; let readings: Int; let good: Int; let average: CollAverage?
}
struct CollGuide: Decodable, Hashable, Sendable { let phase: String; let text: String; let probe: [Double]? }
struct CollPoint: Decodable, Hashable, Sendable { let t: Double; let m: Double }
struct CollOptions: Decodable, Hashable, Sendable {
    let window: Int; let minReadings: Int; let tolerance: Double; let probeSixteenths: Int
}
struct CollSim: Decodable, Hashable, Sendable { let trueOffX: Double; let trueOffY: Double }

/// What is adjusted and how (core/collimate/profiles.py).
struct CollElement: Decodable, Hashable, Sendable {
    let key: String; let title: String; let view: String; let diagram: String; let hardware: String
    let eachTurn: String; let probeSixteenths: Int; let maxSixteenths: Int?; let pushPull: Bool; let locks: Bool
    let note: String; let seenFrom: String
}
struct CollProfile: Decodable, Hashable, Sendable {
    let kind: String; let title: String; let supported: Bool; let elements: [CollElement]; let before: [String]
    let obstruction: Double?; let reason: String
}
/// The active setup's telescope, from `/api/collimate/profile`: ready, or why collimation cannot start.
struct CollTelescope: Decodable, Hashable, Sendable {
    let ready: Bool; let message: String; let setup: String?; let scope: String?; let kind: String?
    let profile: CollProfile?; let obstruction: Double?
}

struct CollState: Decodable, Sendable {
    let started: Double
    let segments: [CollSegment]
    let current: CollAverage?
    let last: CollReading?
    let response: CollResponse?
    let advice: CollAdvice?
    let guide: CollGuide
    let warnings: [String]
    let totalTurns: [Double]
    let history: [CollPoint]
    let options: CollOptions
    let source: String
    let folder: String?
    let running: Bool
    let seq: Int
    let frameName: String
    let files: Int
    let errors: [String]
    let log: String?
    let simulator: CollSim?
    let profile: CollProfile?
    let element: String?
    let equipment: CollTelescope?

    var adjusted: CollElement? { profile?.elements.first { $0.key == element } ?? profile?.elements.first }
}

/// Amber = clockwise (tighten), blue = counter-clockwise: direction is colour-coded, not only glyphs.
enum TurnColor {
    static let clockwise = Color(hex: 0xF2A93B)
    static let counter = Color(hex: 0x6FB3D9)
    static func of(_ turns: Double) -> Color { turns >= 0 ? clockwise : counter }
}

func sixteenthsText(_ n: Int) -> String {
    let whole = n / 16, rest = n % 16
    guard rest > 0 else { return "\(whole)" }
    var a = rest, b = 16
    while a % 2 == 0 { a /= 2; b /= 2 }
    return whole > 0 ? "\(whole) \(a)/\(b)" : "\(a)/\(b)"
}

func directionWords(_ dx: Double, _ dy: Double) -> String {
    let ang = (atan2(-dy, dx) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360)
    let names = ["right", "up-right", "up", "up-left", "left", "down-left", "down", "down-right"]
    return names[Int((ang + 22.5) / 45) % 8]
}
