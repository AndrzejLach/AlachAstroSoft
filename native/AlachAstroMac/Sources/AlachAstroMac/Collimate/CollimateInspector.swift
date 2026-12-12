import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

struct CollimateInspector: View {
    @Environment(CollimateStore.self) private var store
    @AppStorage("advanced.collimate") private var advanced = false

    /// Simple: the source, the advice and recording a turn; Advanced adds telescope, calibration and
    /// settings (ux-audit-2 I8: it had no mode and showed everything at once).
    var body: some View {
        Form {
            if let s = store.state, !s.source.isEmpty {
                InspectorMode(advanced: $advanced)
                CollimateSourceSection(s: s)
                if advanced { CollimateTelescopeSection(s: s) }
                CollimateAdviceSection(s: s)
                if advanced { CollimateCalibrationSection(s: s) }
                CollimateRecordTurnSection(s: s)
                if advanced { CollimateSettingsSection(s: s) }
            } else {
                if let t = store.telescope, let p = t.profile, t.ready {
                    Section("Telescope") {
                        LabeledContent(t.setup ?? "Setup") { Text(p.title) }
                        LabeledContent("Adjust") { Text(p.elements.map(\.title).joined(separator: " or ")) }
                        ForEach(Array(p.before.enumerated()), id: \.offset) { i, b in
                            Text("\(i + 1). \(b)").font(.caption).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                Section("How it works") {
                    Text("1. Defocus a bright star until the secondary's shadow shows clearly; centre it.\n2. Save snapshots from ASICap into the watched folder (or capture short AVIs).\n3. Record two probe turns (A, then B): the app learns your telescope.\n4. Make the advised turns; repeat until collimated.")
                        .font(.callout)
                }
            }
        }
        .formStyle(.grouped)
    }
}

/// Where the frames come from: the camera or a live window (region, follow the star).
struct CollimateSourceSection: View {
    @Environment(CollimateStore.self) private var store
    let s: CollState

    var body: some View {
        @Bindable var store = store
        if s.source == "stream", store.usingCamera {
            Section("Camera") {
                Text(store.capture?.info?.name ?? "Camera").font(.callout)
                Text("Frames come straight from the camera (raw levels, no window capture). Set exposure and gain in the Capture tab: keep the donut's brightest part below 80 %.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Stop the camera", systemImage: "stop.circle") { Task { await store.close() } }
            }
        } else if s.source == "stream" {
            Section("Live window") {
                if let w = store.liveWindow {
                    Text(w.label).font(.callout).lineLimit(2)
                }
                HStack {
                    Button(store.regionMode ? "Drag on the image…" : "Select region") {
                        if store.regionMode { store.regionMode = false } else { store.regionMode = true }
                    }
                    .hint("Drag a rectangle around the star on the image: only that part of the window is measured (keeps the capture program's buttons and text out)")
                    Button("Whole window") { store.region = nil; store.regionMode = false }
                        .disabled(store.region == nil)
                }
                Toggle("Follow the star", isOn: $store.followStar)
                    .hint("Move the region with the star as it drifts after each turn")
                Text("Set the capture program's preview to a fixed zoom with no auto-stretch; keep exposure and gain on manual.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Stop live capture", systemImage: "stop.circle") { Task { await store.close() } }
                    .disabled(!store.isLive)
            }
        }
    }
}

/// The active setup's telescope and the element being adjusted.
struct CollimateTelescopeSection: View {
    @Environment(CollimateStore.self) private var store
    let s: CollState

    var body: some View {
        if let p = s.profile, let el = s.adjusted {
            Section("Telescope") {
                LabeledContent(s.equipment?.setup ?? "Setup") { Text(p.title) }
                if p.elements.count > 1 {
                    Picker("Adjust", selection: Binding(get: { el.key }, set: { k in Task { await store.post("element", ["element": .string(k)]) } })) {
                        ForEach(p.elements, id: \.key) { Text($0.title).tag($0.key) }
                    }
                    .hint("Which mirror you collimate now (starts the calibration over)")
                } else {
                    LabeledContent("Adjust") { Text(el.title) }
                }
                Text(el.hardware + ". " + el.eachTurn).font(.caption).foregroundStyle(.secondary)
                DisclosureGroup("Before you start") {
                    ForEach(Array(p.before.enumerated()), id: \.offset) { i, b in
                        Text("\(i + 1). \(b)").font(.caption).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
    }
}

/// The cell diagram with the advised turns, or the next calibration probe.
struct CollimateAdviceSection: View {
    @Environment(CollimateStore.self) private var store
    let s: CollState

    var body: some View {
        Section("Advice") {
            CellDiagram(advice: s.advice, element: s.adjusted).frame(height: 190).frame(maxWidth: .infinity)
            if let el = s.adjusted, !el.note.isEmpty { Text(el.note).font(.caption).foregroundStyle(.secondary) }
            if let a = s.advice {
                ForEach(a.turns, id: \.screw) { ScrewRow(t: $0, collimated: a.collimated) }
                Text(a.reason).font(.caption).foregroundStyle(.secondary)
                Button { Task { await store.applyAdvice() } } label: {
                    Label("I made these turns", systemImage: "checkmark.circle")
                }
                .buttonStyle(.glassProminent).tint(Theme.astro)
                .disabled(a.collimated || store.busy)
                .hint("Record the advised turns as made (directions \(s.adjusted?.seenFrom ?? "seen from behind the telescope")). \(s.adjusted?.eachTurn ?? "")")
            } else {
                Text(s.guide.text).font(.callout)
                if let p = s.guide.probe, let i = p.firstIndex(where: { $0 != 0 }) {
                    Button { Task { await store.recordProbe() } } label: {
                        Label("I turned \(["A", "B", "C"][i]) \(sixteenthsText(Int((abs(p[i]) * 16).rounded()))) ↻", systemImage: "hand.point.up.left")
                    }
                    .buttonStyle(.glassProminent).tint(TurnColor.clockwise)
                    .disabled(store.busy)
                    .hint("Turn the screw clockwise (\(s.adjusted?.seenFrom ?? "seen from behind the telescope")) first, then record it. Two probes (A, then B) teach the app your telescope: no camera angle or mirror count needed.")
                }
            }
        }
    }
}

/// The learned screw response.
struct CollimateCalibrationSection: View {
    let s: CollState

    var body: some View {
        if let r = s.response {
            Section("Calibration") {
                LabeledContent("Response") { Text(String(format: "%.0f %% per turn", r.gain * 100)).monospacedDigit() }
                LabeledContent("Rotation") { Text(String(format: "%.0f°", r.rotationDeg)).monospacedDigit() }
                LabeledContent("Mirrored") { Text(r.mirrored ? "yes" : "no") }
                LabeledContent("Fit") { Text(String(format: "%.0f %% misfit · %d steps", r.residual * 100, r.steps)).monospacedDigit() }
            }
            .hint("Learned from your recorded turns: how far one turn moves the shadow, and in which direction on the sensor. Every correction refines it.")
        }
    }
}

/// A turn the app did not suggest, recorded by hand.
struct CollimateRecordTurnSection: View {
    @Environment(CollimateStore.self) private var store
    let s: CollState
    @State private var confirmReset = false

    var body: some View {
        @Bindable var store = store
        Section("Record a turn") {
            Picker("Screw", selection: $store.manualScrew) {
                Text("A").tag(0); Text("B").tag(1); Text("C").tag(2)
            }
            .pickerStyle(.segmented)
            Picker("Amount", selection: $store.manualSixteenths) {
                ForEach([1, 2, 4, 8, 16], id: \.self) { Text(sixteenthsText($0) + " turn").tag($0) }
            }
            Picker("Direction", selection: $store.manualClockwise) {
                Text("↻ clockwise").tag(true); Text("↺ counter").tag(false)
            }
            .pickerStyle(.segmented)
            HStack {
                Button("Record") { Task { await store.recordManual() } }.disabled(store.busy)
                Spacer()
                Button("Undo last") { Task { await store.post("undo") } }.disabled(s.segments.count < 2)
                Button("Start over", role: .destructive) { confirmReset = true }
                    .confirmationDialog("Start over?", isPresented: $confirmReset) {
                        Button("Start over", role: .destructive) { Task { await store.post("reset") } }
                    } message: {
                        Text("Drops the recorded turns and what the app learned about the screws; the session log so far is kept.")
                    }
            }
        }
        .hint("Any turn you made that the app did not suggest. Clockwise = \(s.adjusted?.seenFrom ?? "seen from behind the telescope").")
    }
}

/// Averaging, tolerance, probe size and the session log.
struct CollimateSettingsSection: View {
    @Environment(CollimateStore.self) private var store
    let s: CollState

    var body: some View {
        Section("Settings") {
            Picker("Average", selection: Binding(get: { s.options.window }, set: { v in Task { await store.setOption("window", Double(v)) } })) {
                ForEach([3, 5, 10, 20, 40], id: \.self) { Text("\($0) frames").tag($0) }
            }
            .hint("Frames averaged per step: more frames beat the seeing down")
            Picker("Tolerance", selection: Binding(get: { s.options.tolerance }, set: { v in Task { await store.setOption("tolerance", v) } })) {
                ForEach([0.01, 0.02, 0.03, 0.05], id: \.self) { Text(String(format: "%.0f %%", $0 * 100)).tag($0) }
            }
            .hint("Offset (fraction of the donut radius) counted as collimated")
            Picker("Probe", selection: Binding(get: { s.options.probeSixteenths }, set: { v in Task { await store.setOption("probe_sixteenths", Double(v)) } })) {
                ForEach([1, 2, 4], id: \.self) { Text(sixteenthsText($0) + " turn").tag($0) }
            }
            .hint("Size of the calibration turns")
            if let log = s.log {
                Button("Reveal session log", systemImage: "doc.text") {
                    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: log)])
                }
            }
        }
    }
}
