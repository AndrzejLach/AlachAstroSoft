import AppKit
import SwiftUI

struct SimInspector: View {
    @Environment(SimulationStore.self) private var store
    @AppStorage("advanced.simulation") private var advanced = false

    var body: some View {
        @Bindable var store = store
        Form {
            InspectorMode(advanced: $advanced)
            SimSurfaceSection()   // what is drawn first, then how it is compared, then saving (ux-audit-2 I4)
            if advanced { Section("Light") {
                Picker("Shading", selection: $store.shading) {
                    Text("Phase").tag("phase"); Text("Limb").tag("limb"); Text("Flat").tag("flat")
                }
                .pickerStyle(.segmented)
                .hint("Phase: lit by the Sun with the terminator; Limb: limb darkening only; Flat: no shading")
                Picker("Limb darkening", selection: $store.ldMode) {
                    Text("From the image").tag("fit"); Text("From the map").tag("map"); Text("Fixed").tag("fixed")
                }
                if store.ldMode == "fixed" {
                    LabeledContent("k") {
                        HStack {
                            SteppedSlider(value: $store.ldK, range: 0.3...1.3, step: 0.01)
                            Text(String(format: "%.2f", store.ldK)).font(.caption.monospacedDigit()).frame(width: 40, alignment: .trailing)
                        }
                    }
                    .hint("Minnaert k: 0.5 strong darkening toward the limb, 1 none")
                }
            }
            if store.isSaturn {
                Section("Rings") {
                    Picker("Rings", selection: $store.rings) {
                        Text("Auto").tag("auto"); Text("Ring map").tag("map"); Text("Nominal").tag("nominal"); Text("Off").tag("off")
                    }
                    .hint("Ring map: the night's ring map; Nominal: published optical depths and a brightness model fitted on real nights")
                }
            }
            Section("Moons") {
                Toggle("Moons", isOn: $store.moons)
                Toggle("Moon shadows", isOn: $store.moonShadows)
            }
            Section("Look") {
                Toggle("Match the image's levels", isOn: $store.matchLevels)
                Toggle("Match the image's sharpness", isOn: $store.matchBlur)
                    .hint("Blur the simulation like the image's limb (the map's interior already holds the seeing)")
                LabeledContent("Grid") {
                    HStack {
                        SteppedSlider(value: $store.gridDeg, range: 5...45, step: 5)
                        Text("\(Int(store.gridDeg))°").font(.caption.monospacedDigit()).frame(width: 32, alignment: .trailing)
                    }
                }
                .hint("Spacing of the outlines' latitude and longitude lines")
            } }
            if store.moment == nil { SimCompareSection() }
            if let r = store.shown?.reply { SimFacts(reply: r) }
        }
        .formStyle(.grouped)
    }
}

/// The map on the simulated planet: which map, reference-map downloads, longitude offset, colour.
struct SimSurfaceSection: View {
    @Environment(SimulationStore.self) private var store
    @State private var ownMap = false

    var body: some View {
        @Bindable var store = store
        Section("Surface") {
            Picker("Map", selection: $store.texture) {
                Text("Auto").tag("auto")
                Text("None (plain disc)").tag("none")
                ForEach(store.sources?.maps ?? [], id: \.path) { m in
                    Text(mapLabel(m)).tag(m.path)
                }
            }
            .hint("Auto takes the image's night map, else a combined map, nearest in time")
            if let a = store.sources?.auto, store.texture == "auto" {
                Text(a.reason).font(.caption).foregroundStyle(.secondary)
            }
            ForEach((store.sources?.refmaps ?? []).filter { $0.available && !$0.installed }, id: \.id) { r in
                Button {
                    Task { await store.fetchRefMap(r.id) }
                } label: {
                    Label("Download \(r.title)\(r.size.map { String(format: " (%.0f MB)", Double($0) / 1e6) } ?? "")",
                          systemImage: "arrow.down.circle")
                }
                .disabled(store.fetching != nil)
                .hint("\(r.source). \(r.licence). Downloaded once, checked against its checksum, then used offline")
            }
            if let f = store.fetching {
                HStack { ProgressView().controlSize(.mini); Text(f).font(.caption).lineLimit(1) }
            }
            if let pl = store.sources?.planet {
                Button("Use my own reference map…", systemImage: "map") { ownMap = true }
                    .hint("Add a map you made elsewhere (equirectangular) as a reference map (derot refmaps add)")
                    .sheet(isPresented: $ownMap) {
                        OwnMapSheet(service: store.service, planet: pl) { tif in
                            ownMap = false
                            if let tif, let p = store.path {
                                Task { store.cache.removeAll(); store.shown = nil; await store.open(p); store.texture = tif }
                            }
                        }
                    }
            }
            Toggle("Processed map", isOn: $store.processedMap)
                .hint("Use the map's newest processed version (Process tab). Off: the original, which keeps the stacks' colour")
            LabeledContent("Longitude offset") {
                HStack {
                    SteppedSlider(value: $store.lonOffset, range: -180...180, step: 0.5)
                    Text(String(format: "%+.1f°", store.lonOffset)).font(.caption.monospacedDigit()).frame(width: 52, alignment: .trailing)
                }
            }
            .hint("Turn the map's longitudes (a map from another date, or a drifting system)")
            HStack {
                Button("Reset") { store.lonOffset = 0; store.offsetNote = nil }
                    .disabled(store.lonOffset == 0)
                    .hint("Back to the map's own longitudes (offset 0)")
                Button {
                    Task { await store.fitOffset() }
                } label: {
                    if store.fittingOffset { ProgressView().controlSize(.mini) } else { Text("Fit to image") }
                }
                .disabled(store.fittingOffset || store.shown == nil || store.texture == "none" || store.moment != nil)
                .hint("Turn the map until the simulation matches the image best (searched round the whole planet)")
            }
            if let n = store.offsetNote { Text(n).font(.caption).foregroundStyle(.secondary) }
            Picker("Colour", selection: $store.colour) {
                Text("Auto").tag("auto"); Text("Map").tag("map"); Text("Image").tag("image")
            }
            .pickerStyle(.segmented)
            .hint("Map: the map's own colours. Image: the map's brightness in the image's colour (Auto uses it for reference maps, whose narrow filters tint the belts)")
        }
    }

    private func mapLabel(_ m: SimMap) -> String {
        let name = URL(fileURLWithPath: m.path).deletingPathExtension().lastPathComponent
        let gap = m.gapDays.map { String(format: " · %+.1f d", $0) } ?? ""
        let kind = m.kind == "reference" ? "Reference: " : m.kind == "user" ? "Added: " : ""
        return "\(kind)\(name)\(gap)"
    }
}
