import AppKit
import SwiftUI

/// Animation of the processed images of the open folder: frame rate, reversed sequence, format.
struct AnimationPanel: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Form {
            Section {
                LabeledContent("Processed images") {
                    Text("\(store.animFrames)").monospacedDigit()
                        .foregroundStyle(store.animFrames < 2 ? Theme.run : .primary)
                }
                if store.animFrames < 2 {
                    Text("Process the folder first (Apply to folder): animations are made from processed images only.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            } header: {
                Text(store.animFolder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Animation")
            }
            Section {
                LabeledContent("Frame rate") {
                    HStack {
                        TextField("fps", value: $store.animFps, format: .number.precision(.fractionLength(0...1)))
                            .labelsHidden().frame(width: 50).multilineTextAlignment(.trailing)
                        Stepper("", value: $store.animFps, in: 1...60, step: 1).labelsHidden()
                        Text("fps").foregroundStyle(.secondary)
                    }
                }
                Toggle("Add reversed sequence at the end", isOn: $store.animReverse)
                    .hint("Plays forward, then backward (1 2 3 4 3 2 …), so the loop has no jump")
                Picker("Format", selection: $store.animFormat) {
                    Text("GIF").tag("gif")
                    Text("APNG").tag("apng")
                    Text("WebP").tag("webp")
                    Text("GIF + APNG + WebP").tag("all")
                }
                if store.animFrames >= 2 {
                    let n = store.animReverse && store.animFrames > 2 ? 2 * store.animFrames - 2 : store.animFrames
                    Text("\(n) frames · \(String(format: "%.1f", Double(n) / max(store.animFps, 0.1))) s per loop")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Section {
                Button { Task { await store.makeAnimation() } } label: {
                    Label("Make animation", systemImage: "film.stack").frame(maxWidth: .infinity)
                }
                .hint("Make animation", "Write the animation of the processed images in the formats ticked above.")
                .buttonStyle(.glassProminent).tint(Theme.astro)
                .disabled(store.animFrames < 2 || store.job?.running == true)
                ForEach(store.animations, id: \.self) { a in
                    HStack {
                        Label(URL(fileURLWithPath: a).lastPathComponent, systemImage: "play.rectangle").lineLimit(1)
                        Spacer()
                        Button("Open") { NSWorkspace.shared.open(URL(fileURLWithPath: a)) }.buttonStyle(.borderless)
                    }
                    .font(.callout)
                }
                if !store.animations.isEmpty {
                    Button("Reveal in Finder", systemImage: "folder") {
                        NSWorkspace.shared.activateFileViewerSelecting(store.animations.map { URL(fileURLWithPath: $0) })
                    }
                }
            }
        }
        .formStyle(.grouped)
    }
}
