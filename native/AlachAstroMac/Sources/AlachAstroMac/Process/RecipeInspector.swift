import AppKit
import SwiftUI

struct RecipeInspector: View {
    @Environment(ProcessStore.self) private var store
    @AppStorage("recipeGroup") private var group = "Auto"

    private var groups: [String] { store.meta?.groups ?? [] }
    private func steps(in g: String) -> [ProcStep] {
        let skip = Set(store.info?.skipSteps ?? [])
        return (store.meta?.steps ?? []).filter { ($0.group ?? "Other") == g && !skip.contains($0.key) }
    }
    /// First tab: Auto + the five macro sliders (was "Simple"); then one tab per tool group.
    private static let autoTab = "Auto"

    /// One Form like every other inspector, but no Simple/Advanced switch (owner, 2026-12-12): tabs for
    /// Auto and each tool group (was a Tools menu), then that group's steps.
    var body: some View {
        let tab = group == Self.autoTab || groups.contains(group) ? group : Self.autoTab
        Form {
            Section {
                Picker("Tools", selection: $group) {
                    Text(Self.autoTab).tag(Self.autoTab)
                    ForEach(groups, id: \.self) { g in Text(g).tag(g) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .hint("Auto, then the tools grouped by what they do. The image is always processed in this order: "
                      + (store.meta?.steps ?? []).map(\.title).joined(separator: " → "))
            }
            if tab == Self.autoTab {
                SimpleRecipe()
            } else {
                let shown = steps(in: tab)
                if tab == "Finish" { FinishHeader() }
                ForEach(shown) { step in
                    StepSection(step: step, last: step.key == shown.last?.key)
                }
            }
        }
        .formStyle(.grouped)
        // in words, on every tab: a tester could not tell what the toolbar's save icon did
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 10) {
            SaveDestination()
            HStack(spacing: 10) {
                Button { Task { await store.saveImage() } } label: { Text("Save").frame(maxWidth: .infinity) }
                    .hint("Save  ⌘S", "A new _proc version, in the format and folder set above.")
                Button { Task { await store.exportImage() } } label: { Text("Export…").frame(maxWidth: .infinity) }
                    .hint("Export…  ⇧⌘E", "TIFF, PNG or JPEG, with the name and in the folder you choose.")
            }
            .controlSize(.large)
            .tint(Theme.ink)   // the graphite control tint made both look switched off
            .disabled(store.path == nil)
            }
            .padding(.horizontal, 16).padding(.vertical, 10)
            .background(.bar)
        }
    }
}

/// Format and folder of Save and Apply to folder, above the Save button.
struct SaveDestination: View {
    @Environment(ProcessStore.self) private var store
    var body: some View {
        @Bindable var store = store
        HStack(spacing: 8) {
            Picker("Format", selection: $store.saveFormat) {
                ForEach(ProcessStore.saveFormats, id: \.0) { f in Text(f.1).tag(f.0) }
            }
            .labelsHidden().fixedSize()
            .hint("Format", "For Save and Apply to folder. TIFF and PNG keep 16 bits; JPEG is 8-bit (quality 95), small, for sharing. Maps are always saved as TIFF.")
            Menu {
                Button("Beside the image") { store.saveFolder = nil }
                Button("Choose folder…") { store.pickSaveFolder() }
            } label: {
                Label(store.saveFolder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Beside the image", systemImage: "folder")
                    .lineLimit(1).truncationMode(.middle)
            }
            .frame(maxWidth: .infinity)
            .hint("Folder", (store.saveFolder ?? "Beside the image, with the settings used.")
                  + " A folder of your own gets the pictures only; the Simulation tab and animations use the ones saved beside the image.")
        }
    }
}

/// Process → Auto tab: Auto all, then Sharpen / Noise / Brightness / Contrast / Colour over it
/// (sections of the inspector's Form).
struct SimpleRecipe: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        Group {
            Section {
                Button { Task { await store.autoAll() } } label: {
                    Label(store.autoUnused ? "Auto: set everything from the image" : "Auto again", systemImage: "wand.and.stars")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.glassProminent).alachTint()
                .disabled(store.path == nil)
                .hint("Every step from the image: noise, seeing, brightness. The sliders below adjust what Auto chose.")
                if !store.status.isEmpty { Text(store.status).font(.caption).foregroundStyle(.secondary) }
            }
            Section("Adjust") {
                ForEach(store.meta?.macros ?? []) { m in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(m.label)
                            Spacer()
                            Text(fmt(m, store.macro(m))).monospacedDigit().foregroundStyle(.secondary)
                        }
                        SteppedSlider(value: Binding(get: { store.macro(m) }, set: { store.setMacro(m, $0, dragging: true) }),
                                      range: m.min...m.max, step: (m.max - m.min) / 100,
                                      onEditingChanged: { if !$0 { store.setMacro(m, store.macro(m), dragging: false) } })
                            .accessibilityLabel(m.label)
                            .accessibilityValue(fmt(m, store.macro(m)))
                    }
                    .hint(m.hint)
                    .disabled(store.path == nil || store.autoUnused)
                }
                Toggle("Edge-aware sharpening", isOn: Binding(get: { store.edgeAware }, set: { store.setEdgeAware($0) }))
                    .hint("Edge-aware sharpening", "Keeps steep edges (the limb, the rings, a bright cap) out of the sharpening, so they get no halos. Off: classic wavelets, as in RegiStax.")
                    .disabled(store.path == nil || store.autoUnused)
                Button("Back to Auto") { store.resetMacros() }
                    .disabled(store.macros.isEmpty)
            }
            Section {
                Text("Auto first, then the sliders. Every tool and value: the other tabs. Save (⌘S) writes a new _proc version in the format and folder set below; Export… (⇧⌘E) asks for a name each time.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func fmt(_ m: ProcMacro, _ v: Double) -> String {
        m.default == 0 ? (v >= 0 ? "+" : "") + String(format: "%.2f", v) : String(format: "%.0f %%", v * 100)
    }
}

/// One tool: header (on/off, Auto) and its sliders. Switched off, its rows are hidden (ux-audit-2 I3:
/// dimmed rows of every tool that is off filled the inspector); the values are kept.
struct StepSection: View {
    @Environment(ProcessStore.self) private var store
    let step: ProcStep
    /// The group's last tool: no separator under it.
    var last = false

    private static let choiceNames = ["psf": "PSF", "layers": "Edges", "orient": "Direction"]

    /// Controls that apply to the chosen method/PSF only (e.g. Wiener K only for Wiener).
    private func visible(_ c: ProcControl) -> Bool {
        (c.when ?? [:]).allSatisfy { field, allowed in allowed.contains(store.choice(step.key, field)) }
    }

    var body: some View {
        let on = store.recipe[step.key]?["enabled"]?.bool == true
        Section {
            if on { Group {
                ForEach(step.choices ?? [], id: \.field) { c in
                    Picker(Self.choiceNames[c.field] ?? c.field.capitalized,
                           selection: Binding(get: { store.choice(step.key, c.field) }, set: { store.setChoice(step.key, c.field, $0) })) {
                        ForEach(c.options, id: \.value) { o in Text(o.label).tag(o.value) }
                    }
                    .hint(c.hint)
                }
                if step.key == "deconv" { PsfPreview() }
                ForEach(rows(step).filter { visible($0.control) && !(step.key == "finish_colour" && $0.key.index != nil) }, id: \.id) { r in
                    ProcSlider(key: r.key, label: r.label, control: r.control)
                }
                if step.key == "finish_tone" { CurveEditor() }
                if step.key == "finish_colour" { ColourMixer(step: step) }
                if step.key == "frame" { FrameFooter() }
                if step.key == "color" {
                    Picker("Palette", selection: Binding(get: { store.palette }, set: { store.setPalette($0) })) {
                        ForEach(store.meta?.palettes ?? [], id: \.value) { p in Text(p.label).tag(p.value) }
                        if !(store.meta?.palettes ?? []).contains(where: { $0.value == store.palette }) {
                            Text(URL(fileURLWithPath: store.palette).lastPathComponent).tag(store.palette)
                        }
                    }
                    .hint("Colours of the planet by brightness, taken from NASA true-colour images (or a reference image of yours)")
                }
            } }
        } header: {
            VStack(spacing: 8) {
                // switch first, then the name (owner); taller rows; the hint explains the tool
                HStack(spacing: 10) {
                    HStack(spacing: 10) {
                        Toggle(step.title, isOn: Binding(get: { on }, set: { store.setEnabled(step.key, $0) }))
                            .labelsHidden()
                            .toggleStyle(.switch).controlSize(.mini)
                            .accessibilityLabel(step.title)
                        Text(step.title)
                            .font(Theme.brand(13, .semibold))
                            .foregroundStyle(on ? Theme.ink : Theme.ink.opacity(0.85))
                    }
                    .hint(step.title, step.hint)
                    Spacer()
                    if step.auto != false {
                        Toggle("Auto", isOn: Binding(get: { store.recipe[step.key]?["auto"]?.bool ?? false },
                                                     set: { store.setAuto(step.key, $0) }))
                            .toggleStyle(.checkbox)
                            .disabled(!on)
                            .hint("Auto", "Settings measured from the image (noise, seeing, S/N). Moving a slider switches it to manual.")
                    }
                }
                .padding(.vertical, 6)
                // A tool that is off is only this header (no card), so a line keeps the tools apart.
                if !on && !last { Divider() }
            }
        }
    }
}
