import AppKit
import Charts
import SwiftUI

/// The recommended preset as one line, with the reasons behind "Why?" (ux-audit-2 I1/I2: the whole rule
/// log used to fill the top of the inspector). Warnings stay visible; Edit only in Advanced; the rating
/// only once a result has been saved. The inspector's one primary action is "Save image" below.
struct RecommendationCard: View {
    var advanced = false
    @Environment(DerotateStore.self) private var store
    @State private var why = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let c = store.analysis?.card {
                Text(LocalizedStringKey("**\(c.referenceLabel) UT** · ±\(c.windowHalfMin.formatted()) min · \(c.included) of \(c.total) stacks"))
                    .font(.callout)
                    .help("Limb fit \(c.fitMode)" + (c.moons ? " · moons on" : "") + (c.rings ? " · rings on" : ""))
                ForEach(c.warnings, id: \.self) { w in
                    Label(w, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(Theme.run)
                }
                DisclosureGroup("Why", isExpanded: $why) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Limb fit \(c.fitMode)" + (c.moons ? " · moons on" : "") + (c.rings ? " · rings on" : "")).font(.caption)
                        ForEach(c.reasons + c.leftOut, id: \.self) { r in Text("• " + r).font(.caption) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .foregroundStyle(.secondary)
                }
                .font(.caption)
            } else {
                Text(store.analysing ? "Analysing the session…" : "Recommended preset: open a session.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            HStack {
                Button("Apply") { Task { await store.applyRecommended(save: true) } }
                    .help("Use the recommended stacks, weights, reference and window")
                if advanced {
                    Button("Edit") { Task { await store.applyRecommended(save: false) } }
                        .help("Load the recommendation into the controls to adjust it")
                }
                Button("Derotate now") { Task { await store.derotateRecommended() } }
                    .help("Apply the recommendation and derotate with it")
            }
            .buttonStyle(.glass).tint(nil)
            .disabled(store.analysis?.card == nil || store.frames.isEmpty || store.running)
            if store.canRate {
                Picker("Rate result", selection: Binding(get: { store.rating }, set: { n in store.rating = n; if n > 0 { Task { await store.rate(n) } } })) {
                    Text("Rate result…").tag(0)
                    Text("1 poor").tag(1); Text("2").tag(2); Text("3").tag(3); Text("4").tag(4); Text("5 excellent").tag(5)
                }
                .labelsHidden()
            }
        }
    }
}
