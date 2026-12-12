import AppKit
import SwiftUI

/// What each compare mode draws (which pictures Save writes: SavePicturesSheet).
struct SimCompareSection: View {
    @Environment(SimulationStore.self) private var store

    private func layer(_ key: String, _ title: String) -> some View {
        Toggle(title, isOn: Binding(get: { store.layers.contains(key) },
                                    set: { if $0 { store.layers.insert(key) } else { store.layers.remove(key) } }))
    }

    var body: some View {
        @Bindable var store = store
        Section("Compare") {
            switch store.mode {
            case "blink":
                LabeledContent("Each picture") {
                    HStack {
                        SteppedSlider(value: $store.blinkSecs, range: 0.2...2, step: 0.1)
                        Text(String(format: "%.1f s", store.blinkSecs)).font(.caption.monospacedDigit()).frame(width: 40, alignment: .trailing)
                    }
                }
                Text("Hold Space on the picture to keep the simulation up.").font(.caption).foregroundStyle(.secondary)
            case "swipe":
                Toggle("Horizontal divider", isOn: $store.dividerHorizontal)
                    .onChange(of: store.dividerHorizontal) { store.divider = nil }
                Button("Divider through the planet") { store.divider = nil }
                Text("Drag on the picture to move the divider; arrow keys nudge it (⇧ by 10 px).").font(.caption).foregroundStyle(.secondary)
            case "overlay":
                LabeledContent("Simulation") {
                    HStack {
                        SteppedSlider(value: $store.blend, range: 0...1, step: 0.05)
                        Text("\(Int((store.blend * 100).rounded())) %").font(.caption.monospacedDigit()).frame(width: 40, alignment: .trailing)
                    }
                }
                .hint("Blend the simulation over the image")
            default:
                Toggle("Simulation on the left", isOn: $store.swapped)
            }
            if store.mode == "overlay" || store.showOutlines || store.saveOutlinesOn != "none" {
                DisclosureGroup("Outlines", isExpanded: $store.outlinesExpanded) {
                    if store.mode == "side" || store.mode == "blink" {
                        Picker("On", selection: $store.outlinesOn) {
                            Text("Image").tag("image"); Text("Simulation").tag("simulation"); Text("Both").tag("both")
                        }
                        .pickerStyle(.segmented)
                    }
                    layer("limb", "Limb")
                    layer("terminator", "Terminator")
                    layer("lon0", "Longitude 0 (amber)")
                    layer("cm", "Central meridian")
                    layer("grid", "Latitude and longitude grid")
                    if store.isSaturn { layer("rings", "Ring edges and ring shadow") }
                    layer("moons", "Moons and shadows")
                }
            }
        }
        Section {
            Button { store.showSaveSheet = true } label: {
                Label("Save pictures…", systemImage: "square.and.arrow.down").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass).tint(nil)
            .disabled(store.shown == nil || store.saving)
            .hint("Choose the comparison pictures, then write them into the image folder's simulated/")
        }
    }
}

/// Which pictures Save writes, and the outlines on them; Save writes them into simulated/.
struct SavePicturesSheet: View {
    @Environment(SimulationStore.self) private var store
    @Environment(\.dismiss) private var dismiss

    private func kind(_ key: String, _ title: String) -> some View {
        Toggle(title, isOn: Binding(get: { store.saveKinds.contains(key) },
                                    set: { if $0 { store.saveKinds.insert(key) } else { store.saveKinds.remove(key) } }))
    }

    var body: some View {
        @Bindable var store = store
        VStack(alignment: .leading, spacing: 0) {
            Text("Save pictures").font(.title2.weight(.semibold)).padding([.horizontal, .top], 20)
            Form {
                Section("Pictures") {
                    kind("side", "Side by side")
                    kind("overlay", "Outlines on the image")
                    kind("swipe", "Swipe (half and half)")
                    kind("blink", "Blink animation (WebP)")
                }
                Section {
                    Picker("Outlines on", selection: $store.saveOutlinesOn) {
                        Text("None").tag("none"); Text("Image").tag("image"); Text("Simulation").tag("simulation"); Text("Both").tag("both")
                    }
                    .hint("Which pictures of side by side, swipe and blink get the outlines (the overlay picture always has them)")
                } footer: {
                    Text("Into the image folder's simulated/, with the simulation itself and its settings (.sim.json).")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .formStyle(.grouped)
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Save") { dismiss(); Task { await store.save() } }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent).alachTint()
                    .disabled(store.shown == nil || store.saving || store.saveKinds.isEmpty)
            }
            .padding(20)
        }
        .frame(width: 420)
    }
}
