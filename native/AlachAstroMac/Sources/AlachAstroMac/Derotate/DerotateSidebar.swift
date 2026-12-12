import AppKit
import Charts
import SwiftUI

/// Derotation options (right inspector): reference, window, outputs, rolling.
struct DerotateSidebar: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app
    @AppStorage("advanced.derotate") private var advanced = false

    var body: some View {
        Form {
            InspectorMode(advanced: $advanced)
            Section("Recommended") { RecommendationCard(advanced: advanced) }
            DerotateReferenceSection(advanced: advanced)
            if advanced { DerotateRollingSection() }
            if app.uvir.venus { ColourSection() }
            Section {
                Button { app.select(.maps) } label: {
                    Label("Maps and globe…", systemImage: AppTab.maps.symbol).frame(maxWidth: .infinity)
                }
                .buttonStyle(.glass).tint(nil)
                .hint("Explore → Maps: a map of the whole night from the stacks in use, polar views, the 3D globe")
            }
        }
        .formStyle(.grouped)
    }
}

/// Reference time, window, series step, system, view and outputs, with the derotate buttons.
struct DerotateReferenceSection: View {
    var advanced = true
    @Environment(DerotateStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Section("Reference") {
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Reference time")
                    Spacer()
                    Text(store.refLabel).font(Theme.brand(13, .medium).monospacedDigit())
                }
                SteppedSlider(value: $store.refFraction, range: 0...1, step: 0.001) {
                    Text("Reference time")
                } onEditingChanged: { editing in
                    if !editing { store.referenceReleased() }
                }
                .labelsHidden()
                .disabled(store.frames.isEmpty)
                HStack {
                    Text(store.frames.first?.time ?? "first frame")
                    Spacer()
                    Text(store.frames.last?.time ?? "last frame")
                }
                .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }
            .hint("The moment the derotated image shows: every stack is rotated to this time. Drag between the first and the last frame of the session.")
            LabeledContent {
                HStack {
                    TextField("Window", value: $store.windowMin, format: .number.precision(.fractionLength(0...1)))
                        .labelsHidden().frame(width: 60).multilineTextAlignment(.trailing)
                    Stepper("", value: $store.windowMin, in: 0.5...240, step: 1).labelsHidden()
                    Text("min").foregroundStyle(.secondary)
                }
            } label: {
                Text("Window")
                Text("stacks within ±\((store.windowMin / 2).formatted(.number.precision(.fractionLength(0...1)))) min of the reference")
            }
            .hint("Total time span of stacks combined into one image, centred on the reference time")
            if advanced { LabeledContent("Series step") {
                HStack {
                    TextField("Series step", value: $store.everyMin, format: .number.precision(.fractionLength(0...1)))
                        .labelsHidden().frame(width: 60).multilineTextAlignment(.trailing)
                    Stepper("", value: $store.everyMin, in: 0.5...60, step: 0.5).labelsHidden()
                    Text("min").foregroundStyle(.secondary)
                }
            }
            Picker("System", selection: $store.system) {
                ForEach(store.systems, id: \.name) { Text($0.label).tag($0.name) }
            }
            Picker("View", selection: $store.view) {
                Text("Corrected (unmirrored, axis up)").tag("corrected")
                Text("As captured").tag("captured")
            }
            Picker("Outputs", selection: $store.outputs) {
                Text("Raw + preview").tag("both")
                Text("Raw only (main)").tag("raw")
                Text("Preview only (_conv)").tag("preview")
            }
            .hint("Raw: derotated unsharpened stacks, for your final processing.\nPreview: the same derotation of the sharpened _conv stacks, to judge it right away.")
            }
            HStack {
                Button("Preview") { Task { await store.run("preview") } }
                    .keyboardShortcut(.return, modifiers: .command)
                    .hint("Derotate with these options and show the result (⌘↩)")
                Button("Save image") { Task { await store.run("save") } }.buttonStyle(.glassProminent).alachTint()
                if advanced { Button("Save series") { Task { await store.run("series") } } }
            }
            .buttonStyle(.glass).tint(nil)
            .disabled(store.frames.isEmpty || store.running)
            Text(store.status).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        }
    }
}

/// Rolling batches: batch size and step, Save rolling, and the folders made.
struct DerotateRollingSection: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var store = store
        Section("Rolling") {
            Stepper("Batch \(store.batchSize) frames", value: $store.batchSize, in: 2...60)
                .hint("Rolling: each image from N consecutive frames (1-N, 2-N+1, ...)")
            Stepper("Step \(store.batchStep)", value: $store.batchStep, in: 1...30)
            Button { Task { await store.run("rolling") } } label: {
                Label("Save rolling", systemImage: "film.stack").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass).tint(nil)
            .disabled(store.frames.isEmpty || store.running)
            .hint("Derotate every batch of consecutive selected frames, for an animation")
            Text("Derotated images only, no processing: raw stacks → rolling-N\(store.batchSize)\(store.batchStep > 1 ? "-s\(store.batchStep)" : "")/raw, _conv stacks → …/conv. Process one folder, then make the animation in the Process tab.")
                .font(.caption).foregroundStyle(.secondary)
            ForEach(store.rollingDirs, id: \.self) { d in
                HStack {
                    Label(URL(fileURLWithPath: d).lastPathComponent, systemImage: "folder").font(.callout)
                    Spacer()
                    Button("Process & animate") {
                        store.outcomeFolder = d; store.outcomeImage = nil; store.outcomeGen += 1
                        app.select(.process)   // Process loads this outcome when it appears
                    }
                    .buttonStyle(.borderless)
                    .hint("Open this folder in the Process tab: Apply to folder, then Animation")
                }
            }
            if !store.rollingDirs.isEmpty {
                Button("Reveal in Finder", systemImage: "folder") { store.revealRolling() }
            }
        }
    }
}
