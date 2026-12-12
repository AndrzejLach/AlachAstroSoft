import AppKit
import Charts
import SwiftUI

// MARK: - models (derot.service.derotate_api)

struct DerotFrame: Decodable, Identifiable, Hashable, Sendable {
    let tag: String; let time: String; let path: String; let name: String
    let selected: Bool; let why: String; let score: Int; let fit: Double?
    let badge: String; let raw: String?; let conv: String?; let weight: Double
    let rgb: Double?; let rgbTip: String?
    var id: String { tag }
}
struct DerotSystem: Decodable, Hashable, Sendable { let name: String; let label: String }
struct DerotState: Decodable, Sendable {
    let folder: String; let frames: [DerotFrame]; let systems: [DerotSystem]
    let defaultSystem: String?; let spanMin: Double; let minSharpness: Double
    let missing: Int; let inUse: Int; let recApplied: Bool; let status: String
    let referenceFraction: Double?; let windowMin: Double?
}
struct ChartPoint: Decodable, Identifiable, Sendable {
    let tag: String; let min: Double; let score: Double; let alt: Double?
    let `in`: Bool; let label: String; let measured: Bool
    var id: String { tag }
}
struct RecCard: Decodable, Sendable {
    let referenceUtc: String; let referenceLabel: String; let referenceFraction: Double?
    let referenceMin: Double; let windowHalfMin: Double; let included: Int; let total: Int
    let fitMode: String; let moons: Bool; let rings: Bool
    let reasons: [String]; let leftOut: [String]; let warnings: [String]
}
struct SessionAnalysisDTO: Decodable, Sendable {
    let points: [ChartPoint]; let frac0Min: Double; let spanMin: Double; let card: RecCard?
}
