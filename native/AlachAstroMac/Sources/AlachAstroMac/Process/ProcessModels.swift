import AppKit
import SwiftUI

// MARK: - models (derot.service.process_api)

struct ProcControl: Decodable, Hashable, Sendable {
    let field: String; let index: Int?; let label: String; let hint: String
    let min: Double; let max: Double; let step: Double; let decimals: Int; let parts: Int
    var when: [String: [String]]? = nil   // shown only when the step's choices match
}
struct ProcChoice: Decodable, Hashable, Sendable { let field: String; let hint: String; let options: [ProcPalette] }
struct PsfCandidate: Decodable, Hashable, Sendable { let name: String; let why: String?; let snr: Double?; let fwhmPx: Double? }
struct PsfInfo: Decodable, Sendable {
    let source: String; let fwhmPx: Double; let ellipticity: Double; let snr: Double; let radiusPx: Int
    let perChannel: Bool; let moons: [String]; let note: String; let candidates: [PsfCandidate]
    var stacks: Int? = nil   // derotated image: source stacks whose moons were co-added
}
struct ProcStep: Decodable, Identifiable, Sendable {
    let key: String; let title: String; let hint: String; let controls: [ProcControl]
    var group: String? = nil
    var choices: [ProcChoice]? = nil
    var auto: Bool? = nil   // false: set by hand only (the Finish tab's steps)
    var id: String { key }
}
struct ProcPalette: Decodable, Hashable, Sendable { let value: String; let label: String }
struct ProcMeta: Decodable, Sendable {
    let steps: [ProcStep]; let builtins: [String]; let palettes: [ProcPalette]; let recipe: JSONValue
    var groups: [String]? = nil
    var neutral: JSONValue? = nil   // every step off, values that leave the image unchanged
    var finish_steps: [String]? = nil   // the Finish tab's steps (this reply is decoded as it is)
    var finish_presets: [String]? = nil
    var macros: [ProcMacro]? = nil   // Simple mode's sliders (controls.MACROS)
}
struct ProcMacro: Decodable, Sendable, Identifiable {
    let key: String; let label: String; let min: Double; let max: Double; let `default`: Double; let hint: String
    var id: String { key }
}
struct ProcOpen: Decodable, Sendable {
    struct Rect: Decodable, Sendable { let cx: Double; let cy: Double; let r: Double }
    let path: String; let width: Int; let height: Int; let planet: String?; let measured: Bool
    let planetRect: Rect?
    var map: Bool? = nil   // a planet map: the seen part is processed as the planet
    var skipSteps: [String]? = nil   // steps that need a disc with sky (hidden for maps)
}

/// `GET /api/process/histogram`: counts per bin for R, G, B and luminance (decoded snake_case).
struct ProcHistogram: Decodable, Sendable {
    let r: [Int]?; let g: [Int]?; let b: [Int]?; let l: [Int]
    let bins: Int; let clippedBlackPct: Double; let clippedWhitePct: Double
}

/// One slider position in the recipe: step.field[index][part].
struct ProcKey: Hashable, Sendable { let step: String; let field: String; let index: Int?; let part: Int }

extension JSONValue {
    func value(_ k: ProcKey) -> Double? {
        guard var v = self[k.step]?[k.field] else { return nil }
        if let i = k.index { v = v.array.indices.contains(i) ? v.array[i] : .null }
        if case .array(let a) = v { v = a.indices.contains(k.part) ? a[k.part] : .null }
        return v.double
    }

    mutating func set(_ k: ProcKey, _ x: Double) {
        guard case .object(var root) = self, case .object(var st) = root[k.step] ?? .null else { return }
        let newValue: JSONValue = .number(k.field == "iterations" ? x.rounded() : x)
        if let i = k.index, case .array(var arr) = st[k.field] ?? .null, arr.indices.contains(i) {
            if case .array(var inner) = arr[i], inner.indices.contains(k.part) {
                inner[k.part] = newValue
                arr[i] = .array(inner)
            } else {
                arr[i] = newValue
            }
            st[k.field] = .array(arr)
        } else {
            st[k.field] = newValue
        }
        root[k.step] = .object(st)
        self = .object(root)
    }

    mutating func setStep(_ step: String, _ key: String, _ v: JSONValue) {
        guard case .object(var root) = self, case .object(var st) = root[step] ?? .null else { return }
        st[key] = v
        root[step] = .object(st)
        self = .object(root)
    }
}
