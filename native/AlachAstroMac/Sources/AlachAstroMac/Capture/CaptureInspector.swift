import AppKit
import SwiftUI

/// Order as at the telescope (ux-audit F14): exposure first, then the frame, recording and the
/// view; the ADC helper, USB and white balance only in Advanced.
struct CaptureInspector: View {
    @Environment(CaptureStore.self) private var store
    @AppStorage("advanced.capture") private var advanced = false

    var body: some View {
        @Bindable var store = store
        Form {
            InspectorMode(advanced: $advanced)
            // Simple: exposure, gain, ROI, target, limit, folder, follow (ux-audit-2 I7)
            CaptureExposureSection(advanced: advanced)
            CaptureFrameSection(advanced: advanced)
            CaptureRecordSection(advanced: advanced)
            Section("Display") {
                Toggle("Stretch preview", isOn: $store.stretch)
                    .hint("Brighten the preview only; recorded data are never stretched")
            }
            if advanced { advancedSections }
        }
        .formStyle(.grouped)

    }

    @ViewBuilder private var advancedSections: some View {
        @Bindable var store = store
        AdcSection()
            Section("USB") {
                LabeledContent("USB limit") {
                    HStack {
                        SteppedSlider(value: Binding(get: { Double(store.settings.bandwidth) }, set: { store.settings.bandwidth = Int($0) }),
                                      range: store.controlRange(.bandwidth, 40, 100), step: 1)
                        Text("\(store.settings.bandwidth)").monospacedDigit().frame(width: 30, alignment: .trailing)
                    }
                }
                if store.ranges[.highSpeed] != nil {
                    Toggle("High speed mode", isOn: $store.settings.highSpeed)
                        .hint("Faster readout at 10-bit (ZWO): more fps, slightly more noise")
                }
            }
            if store.info?.bayer != nil {
                Section("White balance") {
                    LabeledContent("Red") {
                        SteppedSlider(value: Binding(get: { Double(store.settings.wbR) }, set: { store.settings.wbR = Int($0) }), range: store.controlRange(.wbR, 1, 99), step: 1)
                    }
                    LabeledContent("Blue") {
                        SteppedSlider(value: Binding(get: { Double(store.settings.wbB) }, set: { store.settings.wbB = Int($0) }), range: store.controlRange(.wbB, 1, 99), step: 1)
                    }
                }
            }
    }
}

/// Target, its preset, recording limit and folder, follow and auto-ingest.
struct CaptureRecordSection: View {
    var advanced = true
    @Environment(CaptureStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var store = store
        Section("Record") {
            HStack {
                Picker("Target", selection: $store.target) {
                    ForEach(CaptureStore.targets, id: \.self) { Text($0).tag($0) }
                }
                Button("Highest") { Task { await store.pickHighest() } }
                    .hint("Pick the planet highest in the sky now (needs your observing site)")
            }
            if store.planets?.site == false {
                HStack {
                    Text("No observing site: altitudes unknown").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Set site…") { app.openSettings("site") }.controlSize(.small)
                }
            }
            if let p = store.planets?.planets.first(where: { $0.planet == store.target.lowercased() }) {
                Text(String(format: "%.1f″ → %.0f px across", p.diameterArcsec, p.discPx / Double(max(store.settings.bin, 1)))
                     + (p.altitudeDeg.map { String(format: " · %.0f° up", $0) } ?? "")
                     + (store.target == "Saturn" ? String(format: " (rings ≈ %.0f px)", p.discPx * 2.25 / Double(max(store.settings.bin, 1))) : ""))
                    .font(.caption).foregroundStyle(.secondary)
                    .hint("From the active equipment setup and the ephemeris now; drawn as the dotted circle")
            }
            if advanced { HStack {
                Text(store.presets[store.target] != nil ? "Uses your last \(store.target) settings" : "\(store.target) defaults")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("Reset") { store.resetPreset() }.controlSize(.small)
                    .disabled(store.presets[store.target] == nil)
                    .hint("Back to the built-in defaults for this target")
            } }
            Picker("Limit", selection: $store.limitKind) {
                Text("Frames").tag("frames"); Text("Seconds").tag("seconds"); Text("None").tag("none")
            }
            .pickerStyle(.segmented)
            if store.limitKind == "frames" {
                LabeledContent("Frames") {
                    TextField("", value: $store.limitFrames, format: .number).labelsHidden()
                        .frame(width: 90).multilineTextAlignment(.trailing)
                }
            } else if store.limitKind == "seconds" {
                LabeledContent("Seconds") {
                    TextField("", value: $store.limitSeconds, format: .number).labelsHidden()
                        .frame(width: 90).multilineTextAlignment(.trailing)
                }
            }
            LabeledContent("Folder") {
                HStack {
                    Text((store.root as NSString).abbreviatingWithTildeInPath).lineLimit(1).truncationMode(.middle)
                    Button("Choose…") { if let d = chooseFolder(prompt: "Use") { store.root = d } }
                }
            }
            .hint("Recordings go to <folder>/<Target>/<date>Z/<date-HHMM_T>-<Target>.ser, like ASICap")
            Toggle("Follow the planet", isOn: $store.follow)
                .hint("Move the ROI on the sensor to keep the planet centred as it drifts (preview and recording)")
            if advanced { Toggle("Ingest + grade each recording", isOn: $store.autoIngest)
                .hint("When a recording ends, find and grade the planet in every frame (like the Stack tab's Analyse), ready to stack") }
        }
        .disabled(store.isRecording)
    }
}

/// Exposure, gain and offset.
struct CaptureExposureSection: View {
    var advanced = true
    @Environment(CaptureStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Section("Exposure") {
            LabeledContent("Exposure") {
                HStack {
                    TextField("", value: Binding(get: { Double(store.settings.exposureUs) / 1000 },
                                                   set: { store.settings.exposureUs = max(1, Int(($0 * 1000).rounded())) }),
                              format: .number.precision(.fractionLength(0...3)))
                        .labelsHidden().frame(width: 70).multilineTextAlignment(.trailing)
                    Text("ms").foregroundStyle(.secondary)
                    Stepper("", value: Binding(get: { Double(store.settings.exposureUs) / 1000 },
                                               set: { store.settings.exposureUs = max(1, Int(($0 * 1000).rounded())) }),
                            in: 0.032...2000, step: 1).labelsHidden()
                }
            }
            .hint("Planets: short enough to freeze the seeing (5–20 ms), long enough for a 50–70 % histogram peak")
            LabeledContent("Gain") {
                HStack {
                    SteppedSlider(value: Binding(get: { Double(store.settings.gain) }, set: { store.settings.gain = Int($0) }),
                                  range: store.controlRange(.gain, 0, 600), step: 1)
                    Text("\(store.settings.gain)").monospacedDigit().frame(width: 36, alignment: .trailing)
                }
            }
            if advanced { LabeledContent("Offset") {
                Stepper("\(store.settings.offset)", value: $store.settings.offset, in: Int(store.controlRange(.offset, 0, 255).lowerBound)...Int(store.controlRange(.offset, 0, 255).upperBound))
                    .monospacedDigit()
            }
            .hint("Black level (ASICap's Brightness): just high enough that no pixel sits at 0") }
        }
    }
}

/// ROI, bit depth, binning, flip and centring on the planet.
struct CaptureFrameSection: View {
    var advanced = true
    @Environment(CaptureStore.self) private var store

    var body: some View {
        @Bindable var store = store
        Section("Frame") {
            if store.isRecording { Text("Frame size and bit depth are fixed while recording.").font(.caption).foregroundStyle(.secondary) }
            Picker("ROI", selection: Binding(get: { RoiPreset.of(store.settings, store.info) },
                                             set: { p in
                                                 let s = p.size(store.info)
                                                 if RoiPreset.of(store.settings, store.info) == .full { store.settings.centerX = 0.5; store.settings.centerY = 0.5 }
                                                 store.settings.width = s.0; store.settings.height = s.1
                                             })) {
                ForEach(RoiPreset.allCases) { Text($0.label).tag($0) }
            }
            .hint("Region of interest: smaller = faster. 480 × 480 fits Saturn and Jupiter at your scale")
            .disabled(store.isRecording)
            if advanced {
            Picker("Bit depth", selection: $store.settings.raw16) {
                Text("RAW8").tag(false)
                Text("RAW16").tag(true).disabled(!(store.info?.raw16 ?? false))
            }
            .pickerStyle(.segmented)
            .disabled(store.isRecording)
            if (store.info?.bins.count ?? 1) > 1 {
                Picker("Bin", selection: $store.settings.bin) {
                    ForEach(store.info?.bins ?? [1], id: \.self) { Text("\($0) × \($0)").tag($0) }
                }
            }
            Picker("Flip", selection: $store.settings.flip) {
                Text("None").tag(0); Text("Horizontal").tag(1); Text("Vertical").tag(2); Text("Both").tag(3)
            }
            }
            Button("Centre on the planet", systemImage: "scope") { store.centreOnTarget() }
                .disabled(!store.live.hasTarget)
                .hint("Move the ROI on the sensor so the planet is in the middle")
        }
    }
}

extension CaptureStore {
    /// A control's range from the camera, else the given bounds (at least one step wide).
    func controlRange(_ c: CamControl, _ lo: Int, _ hi: Int) -> ClosedRange<Double> {
        let r = ranges[c]
        return Double(r?.min ?? lo)...Double(max(r?.max ?? hi, (r?.min ?? lo) + 1))
    }
}
