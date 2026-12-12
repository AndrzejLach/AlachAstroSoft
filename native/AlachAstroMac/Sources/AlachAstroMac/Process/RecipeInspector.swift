import AppKit
import SwiftUI

struct RecipeInspector: View {
    @Environment(ProcessStore.self) private var store
    @AppStorage("recipeGroup") private var group = "Clean"

    private var groups: [String] { store.meta?.groups ?? [] }
    private func steps(in g: String) -> [ProcStep] {
        let skip = Set(store.info?.skipSteps ?? [])
        return (store.meta?.steps ?? []).filter { ($0.group ?? "Other") == g && !skip.contains($0.key) }
    }

    var body: some View {
        VStack(spacing: 0) {
            if !groups.isEmpty {
                Picker("Tools", selection: $group) {
                    ForEach(groups, id: \.self) { g in Text(g).tag(g) }
                }
                .pickerStyle(.segmented).labelsHidden()
                .padding(.horizontal, 14).padding(.top, 12).padding(.bottom, 4)
                .help("Tools grouped by what they do. The image is always processed in this order: "
                      + (store.meta?.steps ?? []).map(\.title).joined(separator: " → "))
            }
            Form {
                ForEach(steps(in: groups.contains(group) ? group : groups.first ?? "")) { step in
                    StepSection(step: step)
                }
            }
            .formStyle(.grouped)
        }
    }
}

/// One tool: header (on/off, Auto) and its sliders. Switched off, the sliders stay where they
/// are, dimmed and disabled, so nothing below moves.
struct StepSection: View {
    @Environment(ProcessStore.self) private var store
    let step: ProcStep

    /// Controls that apply to the chosen method/PSF only (e.g. Wiener K only for Wiener).
    private func visible(_ c: ProcControl) -> Bool {
        (c.when ?? [:]).allSatisfy { field, allowed in allowed.contains(store.choice(step.key, field)) }
    }

    var body: some View {
        let on = store.recipe[step.key]?["enabled"]?.bool == true
        Section {
            Group {
                ForEach(step.choices ?? [], id: \.field) { c in
                    Picker(c.field == "psf" ? "PSF" : c.field.capitalized,
                           selection: Binding(get: { store.choice(step.key, c.field) }, set: { store.setChoice(step.key, c.field, $0) })) {
                        ForEach(c.options, id: \.value) { o in Text(o.label).tag(o.value) }
                    }
                    .help(c.hint)
                }
                if step.key == "deconv" { PsfPreview() }
                ForEach(rows(step).filter { visible($0.control) }, id: \.id) { r in
                    ProcSlider(key: r.key, label: r.label, control: r.control)
                }
                if step.key == "color" {
                    Picker("Palette", selection: Binding(get: { store.palette }, set: { store.setPalette($0) })) {
                        ForEach(store.meta?.palettes ?? [], id: \.value) { p in Text(p.label).tag(p.value) }
                        if !(store.meta?.palettes ?? []).contains(where: { $0.value == store.palette }) {
                            Text(URL(fileURLWithPath: store.palette).lastPathComponent).tag(store.palette)
                        }
                    }
                    .help("Colours of the planet by brightness, taken from NASA true-colour images (or a reference image of yours)")
                }
            }
            .disabled(!on)
            .opacity(on ? 1 : 0.4)
        } header: {
            HStack {
                Toggle(step.title, isOn: Binding(get: { on }, set: { store.setEnabled(step.key, $0) }))
                    .toggleStyle(.switch).controlSize(.mini).tint(Theme.astro)
                    .font(Theme.brand(13, .semibold))
                Spacer()
                Toggle("Auto", isOn: Binding(get: { store.recipe[step.key]?["auto"]?.bool ?? false },
                                             set: { store.setAuto(step.key, $0) }))
                    .toggleStyle(.checkbox)
                    .disabled(!on)
                    .help("Auto: settings measured from the image (noise, seeing, S/N). Moving a slider switches it to manual.")
            }
            .help(step.hint)
        }
    }
}
