import AppKit
import Charts
import SwiftUI

struct RecommendationCard: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        @Bindable var store = store
        VStack(alignment: .leading, spacing: 8) {
            Group {
                VStack(alignment: .leading, spacing: 4) {
                    if let c = store.analysis?.card {
                        Text(LocalizedStringKey("**\(c.referenceLabel) UT** · window ±\(c.windowHalfMin.formatted()) min · \(c.included) of \(c.total) stacks · limb fit \(c.fitMode)"
                             + (c.moons ? " · moons on" : "") + (c.rings ? " · rings on" : "")))
                            .font(.callout)
                        ForEach(c.reasons + c.leftOut, id: \.self) { r in Text("• " + r).font(.caption) }
                        ForEach(c.warnings, id: \.self) { w in Text("• " + w).font(.caption).foregroundStyle(Theme.run) }
                    } else {
                        Text(store.analysing ? "Analysing the session…" : "Recommended preset: open a session.")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Button("Apply") { Task { await store.applyRecommended(save: true) } }
                    .help("Use the recommended stacks, weights, reference and window")
                Button("Edit") { Task { await store.applyRecommended(save: false) } }
                    .help("Load the recommendation into the controls to adjust it")
                Button("Derotate now") { Task { await store.derotateRecommended() } }
                    .buttonStyle(.glassProminent).tint(Theme.astro)
            }
            .buttonStyle(.glass).tint(nil)
            .disabled(store.analysis?.card == nil || store.frames.isEmpty || store.running)
            Picker("Rate result", selection: Binding(get: { store.rating }, set: { n in store.rating = n; if n > 0 { Task { await store.rate(n) } } })) {
                Text("Rate result…").tag(0)
                Text("1 poor").tag(1); Text("2").tag(2); Text("3").tag(3); Text("4").tag(4); Text("5 excellent").tag(5)
            }
            .labelsHidden()
            .disabled(!store.canRate)
        }
    }
}
