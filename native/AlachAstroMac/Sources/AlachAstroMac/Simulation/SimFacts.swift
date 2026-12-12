import AppKit
import SwiftUI

struct SimFacts: View {
    let reply: SimReply
    @Environment(SimulationStore.self) private var store

    private func n(_ k: String) -> Double? { reply.facts[k]?.double }
    private func str(_ k: String) -> String { reply.facts[k]?.string ?? "" }

    /// (label, value) rows, worked out before the view so the type checker stays quick.
    private var rows: [(String, String)] {
        var out: [(String, String)] = []
        if let cm = n("cm") { out.append(("CM", String(format: "%.1f° (System %@)", cm, str("system")))) }
        if let p = n("pole_pa") { out.append(("P", String(format: "%.2f°", p))) }
        if let de = n("de"), let ds = n("ds") { out.append(("De / Ds", String(format: "%+.2f° / %+.2f°", de, ds))) }
        if let ph = n("phase_angle"), ph > 0.5, let lit = n("illuminated_fraction") {
            out.append(("Phase", String(format: "%.1f° (%.1f %% lit)", ph, lit * 100)))
        }
        let tex = reply.facts["texture"]?.string.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "none"
        out.append(("Surface", tex))
        if let g = n("map_gap_days") { out.append(("Map date", String(format: store.moment != nil ? "%+.1f days from the moment" : "%+.1f days from the image", g))) }
        if let c = reply.facts["map_credit"]?.string, !c.isEmpty { out.append(("Map credit", c)) }
        if let r = reply.facts["rings"]?.string, r != "off" { out.append(("Rings", r)) }
        if let k = n("ld_k") { out.append(("Limb darkening", String(format: "k %.2f (%@)", k, str("ld_k_source")))) }
        if let b = n("blur_px"), b > 0 { out.append(("Blur", String(format: "%.2f px", b))) }
        out.append(("Match", reply.match.map { String(format: "%.3f", $0) } ?? "–"))
        return out
    }

    var body: some View {
        Section(store.moment != nil ? "At the moment" : "At the image's time") {
            ForEach(rows, id: \.0) { r in
                LabeledContent(r.0) { Text(r.1).font(.callout.monospacedDigit()).textSelection(.enabled) }
            }
            ForEach(reply.warnings, id: \.self) { w in
                Label(w, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(Theme.run)
            }
        }
    }
}
