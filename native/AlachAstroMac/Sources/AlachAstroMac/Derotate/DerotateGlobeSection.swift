import AppKit
import Charts
import SwiftUI

/// Turn-around animation of the globe (rendered by the service, same as `derot globe`).
struct GlobeSection: View {
    @Environment(DerotateStore.self) private var store

    private func fmt(_ f: String) -> Binding<Bool> {
        Binding(get: { store.globeFormats.contains(f) },
                set: { on in if on { store.globeFormats.insert(f) } else { store.globeFormats.remove(f) } })
    }

    var body: some View {
        @Bindable var store = store
        Section("Globe animation") {
            Picker("Turn", selection: $store.globeTurn) {
                Text("Swing over the seen part").tag("seen")
                Text("Full rotation").tag("full")
            }
            .help("A short night saw only part of the planet: the swing keeps the seen part in front, a full turn shows the unseen side in grey")
            Picker("Shading", selection: $store.globeShading) {
                Text("Limb darkening (like a photo)").tag("limb")
                Text("Flat (like the map)").tag("flat")
                Text("Phase (the night's sunlight)").tag("phase")
            }
            Stepper("\(store.globeFrames) frames", value: $store.globeFrames, in: 12...360, step: 12)
            LabeledContent("Frame rate") {
                HStack {
                    TextField("fps", value: $store.globeFps, format: .number.precision(.fractionLength(0...1)))
                        .labelsHidden().frame(width: 50).multilineTextAlignment(.trailing)
                    Text("fps").foregroundStyle(.secondary)
                }
            }
            Picker("Size", selection: $store.globeSize) {
                Text("400 px").tag(400); Text("600 px").tag(600); Text("900 px").tag(900)
            }
            Picker("Space around", selection: $store.globeMargin) {
                Text("Tight").tag(0.04); Text("Normal").tag(0.12); Text("Wide").tag(0.2)
            }
            .help("Empty space around the planet (or Saturn's rings) on each side of the exported picture")
            HStack {
                ForEach(["webp", "mp4", "gif", "apng"], id: \.self) { f in
                    Toggle(f.uppercased(), isOn: fmt(f)).toggleStyle(.checkbox)
                }
            }
            .help("APNG is lossless, GIF has 256 colours, MP4 plays everywhere")
            if store.globeFormats.contains("webp") {
                Picker("WebP quality", selection: $store.globeWebPQuality) {
                    Text("Lossless").tag(101)
                    Text("95").tag(95); Text("90").tag(90); Text("80").tag(80)
                }
                .help("90 is about 10x smaller than lossless with no visible change; 80 softens fine detail")
            }
            Button { Task { await store.exportGlobe() } } label: {
                Label("Export turn animation", systemImage: "film").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass).tint(nil)
            .disabled(store.running || store.globeFormats.isEmpty)
            .help("Starts from the view on the stage (turn it with the Globe view), saved beside the map")
            if !store.globeFiles.isEmpty {
                Button("Reveal in Finder", systemImage: "folder") { store.revealGlobe() }
            }
            Text(store.globeStatus).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        }
    }
}
