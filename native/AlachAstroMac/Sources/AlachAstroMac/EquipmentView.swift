import AppKit
import SwiftUI

// MARK: - model (mirrors derot.service.equipment_api; snake case converted on decode)

struct EqScope: Codable, Hashable, Sendable {
    var name: String
    var apertureMm: Double
    var focalMm: Double
    var kind: String
    var obstruction: Double?
}

struct EqCamera: Codable, Hashable, Sendable {
    var name: String
    var pixelUm: Double
    var widthPx: Int
    var heightPx: Int
    var colour: String
    var bitDepth: Int
    /// From the catalog or the connected camera; nil = typed in.
    var brand: String? = nil
    var model: String? = nil
}

/// One entry of core/capture/camera_catalog.json (`/api/equipment/catalog`).
struct EqCatalogCamera: Decodable, Hashable, Sendable, Identifiable {
    let brand: String
    let vendor: String
    let model: String
    let name: String
    let sensor: String
    let pixelUm: Double
    let widthPx: Int
    let heightPx: Int
    let colour: String
    let bitDepth: Int
    var id: String { name }

    var camera: EqCamera {
        EqCamera(name: name, pixelUm: pixelUm, widthPx: widthPx, heightPx: heightPx, colour: colour, bitDepth: bitDepth,
                 brand: brand, model: model)
    }
}

struct EqCatalog: Decodable, Sendable { let brands: [String]; let cameras: [EqCatalogCamera] }

extension EqCamera {
    /// Exact values from a camera the app drives (its SDK).
    init(connected c: CameraInfo) {
        self.init(name: c.name, pixelUm: c.pixelUm, widthPx: c.maxWidth, heightPx: c.maxHeight, colour: c.bayer ?? "mono",
                  bitDepth: min(max(c.bitDepth, 8), 16), brand: c.vendor.displayName, model: c.model)
    }

    /// Model names compared without spaces, case or a brand prefix ("ZWO ASI462MC" = "ASI462MC").
    static func modelKey(_ s: String) -> String {
        var k = s.lowercased().replacingOccurrences(of: " ", with: "")
        for p in ["zwo", "playerone", "svbony", "altair", "touptek"] where k.hasPrefix(p) && k.count > p.count { k.removeFirst(p.count) }
        return k
    }

    /// The connected camera of the same model, if its sensor values differ from these.
    func differs(from cams: [CameraInfo]) -> String? {
        guard let model, let c = cams.first(where: { !$0.simulated && Self.modelKey($0.model) == Self.modelKey(model) }) else { return nil }
        var d: [String] = []
        if abs(c.pixelUm - pixelUm) > 0.005 { d.append(String(format: "pixel %.2f µm", c.pixelUm)) }
        if c.maxWidth != widthPx || c.maxHeight != heightPx { d.append("sensor \(c.maxWidth) × \(c.maxHeight)") }
        return d.isEmpty ? nil : "The connected \(c.name) reports " + d.joined(separator: ", ")
    }
}

struct EqSetup: Codable, Hashable, Sendable {
    var name: String
    var scope: String
    var camera: String
    var barlow: Double
    var adc: Bool
}

struct EqOptics: Decodable, Hashable, Sendable {
    let setup: String
    let barlow: Double
    let adc: Bool
    let eflMm: Double
    let fRatio: Double
    let arcsecPerPx: Double
    let rayleighArcsec: Double
    let dawesArcsec: Double
    let nyquistFRatio: Double
    let sampling: String
    let fovArcmin: [Double]?
}

struct EqMeasured: Decodable, Hashable, Sendable { let nights: Int; let barlow: Double; let arcsecPerPx: Double }

struct EqState: Decodable, Sendable {
    let active: String
    let scopes: [EqScope]
    let cameras: [EqCamera]
    let setups: [EqSetup]
    let optics: [String: EqOptics]
    let measured: [String: EqMeasured?]
    let path: String
    let saved: Bool
    /// At least one setup exists (a new user has none: nothing is assumed).
    let configured: Bool?
    let kinds: [String]
    let colours: [String]
}

struct EqPlanet: Decodable, Hashable, Sendable { let planet: String; let diameterArcsec: Double; let discPx: Double; let altitudeDeg: Double? }
struct EqPlanets: Decodable, Sendable { let setup: String; let time: String; let site: Bool?; let planets: [EqPlanet] }

@MainActor @Observable
final class EquipmentStore {
    let service: DerotService
    var state: EqState?
    /// Edited copy; saved as a whole.
    var scopes: [EqScope] = []
    var cameras: [EqCamera] = []
    var setups: [EqSetup] = []
    var active = ""
    var planets: EqPlanets?
    var error: String?
    var catalog: EqCatalog?
    /// Bumped whenever the saved equipment (or the active setup) is read back from the service.
    var revision = 0

    init(service: DerotService) { self.service = service }

    var dirty: Bool {
        guard let s = state else { return false }
        return s.scopes != scopes || s.cameras != cameras || s.setups != setups || s.active != active
    }

    func load() async {
        do {
            let s: EqState = try await service.getJSON("api/equipment")
            apply(s)
            await loadPlanets()
        } catch { self.error = error.localizedDescription }
    }

    private func apply(_ s: EqState) {
        state = s
        scopes = s.scopes; cameras = s.cameras; setups = s.setups; active = s.active
        error = nil
        revision += 1
    }

    func loadCatalog() async {
        if catalog == nil { catalog = try? await service.getJSON("api/equipment/catalog") }
    }

    /// Adds a camera (a unique name if taken); returns its index.
    @discardableResult func addCamera(_ c: EqCamera) -> Int {
        var c = c
        c.name = unique(c.name, in: cameras.map(\.name))
        cameras.append(c)
        return cameras.count - 1
    }

    func loadPlanets() async {
        planets = try? await service.getJSON("api/equipment/planets", ["setup": active])
    }

    func save() async {
        do {
            let s: EqState = try await service.postJSON("api/equipment", body)
            apply(s)
            await loadPlanets()
        } catch { self.error = error.localizedDescription }
    }

    func revert() { if let s = state { apply(s) } }

    func activate(_ name: String) async {
        do {
            let s: EqState = try await service.postJSON("api/equipment/active", ["name": .string(name)])
            apply(s)
            await loadPlanets()
        } catch { self.error = error.localizedDescription }
    }

    private var body: [String: JSONValue] {
        func num(_ v: Double?) -> JSONValue { v.map { .number($0) } ?? .null }
        return [
            "active": .string(active),
            "scopes": .array(scopes.map { .object([
                "name": .string($0.name), "aperture_mm": .number($0.apertureMm), "focal_mm": .number($0.focalMm),
                "kind": .string($0.kind), "obstruction": num($0.obstruction)]) }),
            "cameras": .array(cameras.map { .object([
                "name": .string($0.name), "pixel_um": .number($0.pixelUm), "width_px": .number(Double($0.widthPx)),
                "height_px": .number(Double($0.heightPx)), "colour": .string($0.colour),
                "bit_depth": .number(Double($0.bitDepth)),
                "brand": $0.brand.map { .string($0) } ?? .null, "model": $0.model.map { .string($0) } ?? .null]) }),
            "setups": .array(setups.map { .object([
                "name": .string($0.name), "scope": .string($0.scope), "camera": .string($0.camera),
                "barlow": .number($0.barlow), "adc": .bool($0.adc)]) }),
        ]
    }

    // editing helpers: renaming a scope / camera follows into the setups that use it

    func renameScope(_ i: Int, to new: String) {
        let old = scopes[i].name
        scopes[i].name = new
        for k in setups.indices where setups[k].scope == old { setups[k].scope = new }
    }

    func renameCamera(_ i: Int, to new: String) {
        let old = cameras[i].name
        cameras[i].name = new
        for k in setups.indices where setups[k].camera == old { setups[k].camera = new }
    }

    func renameSetup(_ i: Int, to new: String) {
        if setups[i].name == active { active = new }
        setups[i].name = new
    }

    func unique(_ base: String, in names: [String]) -> String {
        var n = base, k = 2
        while names.contains(n) { n = "\(base) \(k)"; k += 1 }
        return n
    }
}

// MARK: - setup picker (toolbar, every tab)

struct SetupMenu: View {
    @Environment(AppModel.self) private var app
    /// Symbol only (narrow windows); the setup's name stays in the tooltip.
    var compact = false

    var body: some View {
        let eq = app.equipment
        Menu {
            ForEach(eq.state?.setups ?? [], id: \.name) { s in
                Button {
                    Task { await eq.activate(s.name) }
                } label: {
                    if s.name == eq.state?.active { Label(s.name, systemImage: "checkmark") } else { Text(s.name) }
                }
            }
            Divider()
            SettingsLink { Text("Edit Equipment…") }
        } label: {
            let label = eq.state?.configured == false
                ? Label("Set up equipment", systemImage: "exclamationmark.triangle")
                : Label(eq.state?.active ?? "Equipment", systemImage: "scope")
            if compact { label.labelStyle(.iconOnly) } else { label.labelStyle(.titleAndIcon) }
        }
        .menuIndicator(.visible)
        .fixedSize()
        .hint(helpText)
        .task { if eq.state == nil { await eq.load() } }
    }

    private var helpText: String {
        let name = compact ? "\(app.equipment.state?.active ?? "Equipment") · " : ""
        return name + opticsText
    }

    private var opticsText: String {
        guard let s = app.equipment.state, let o = s.optics[s.active] else {
            return "No equipment yet: add a scope, a camera and a setup (image scale, expected disc, ADC checks)"
        }
        return String(format: "Active setup: f/%.1f, %.4f\"/px%@%@", o.fRatio, o.arcsecPerPx,
                      o.barlow > 1 ? String(format: ", barlow %gx", o.barlow) : ", no barlow", o.adc ? ", ADC" : ", no ADC")
    }
}

// MARK: - Settings → Equipment

struct EquipmentSettings: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let eq = app.equipment
        VStack(spacing: 0) {
            TabView(selection: Binding(get: { app.settingsTab }, set: { app.settingsTab = $0 })) {
                SetupsPane().tabItem { Label("Setups", systemImage: "square.stack.3d.up") }.tag("setups")
                ScopesPane().tabItem { Label("Scopes", systemImage: "scope") }.tag("scopes")
                CamerasPane().tabItem { Label("Cameras", systemImage: "camera") }.tag("cameras")
                SitePane().tabItem { Label("Site", systemImage: "location") }.tag("site")
            }
            if app.settingsTab != "site" { equipmentBar(eq) }
        }
        .padding(20)
        .frame(width: 820, height: 600)
        .task { await eq.load() }
    }

    @ViewBuilder private func equipmentBar(_ eq: EquipmentStore) -> some View {
        VStack(spacing: 0) {
            if let e = eq.error {
                Label(e, systemImage: "exclamationmark.triangle").foregroundStyle(Theme.err).font(.callout).padding(.top, 6)
            }
            HStack {
                Text(eq.state.map { $0.saved ? $0.path : "Nothing saved yet: add a scope, a camera, then a setup that combines them" } ?? "")
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                Spacer()
                Button("Revert") { eq.revert() }.disabled(!eq.dirty)
                Button("Save") { Task { await eq.save() } }
                    .keyboardShortcut("s").buttonStyle(.borderedProminent).alachTint().disabled(!eq.dirty && eq.state?.saved == true)
            }
            .padding(.top, 10)
        }
    }
}

// MARK: - Settings → Site

struct SiteState: Decodable, Sendable {
    let lat: Double?; let lon: Double?; let elevationM: Double?; let source: String; let path: String
}

/// Observing site: altitudes ("Highest" in Capture), the ADC dispersion check, airmass and parallactic angle.
private struct SitePane: View {
    @Environment(AppModel.self) private var app
    @State private var state: SiteState?
    @State private var lat = ""
    @State private var lon = ""
    @State private var elev = ""
    @State private var error: String?
    @State private var saved = false

    var body: some View {
        Form {
            Section {
                TextField("Latitude (°, north +)", text: $lat, prompt: Text("e.g. 54.56"))
                TextField("Longitude (°, east +)", text: $lon, prompt: Text("e.g. 18.54"))
                TextField("Elevation (m)", text: $elev, prompt: Text("e.g. 20"))
            } header: {
                Text("Observing site")
            } footer: {
                Text("Used for planet altitudes (Capture → Highest), the ADC dispersion check, airmass and the parallactic angle in the session analysis. Decimal degrees: south and west are negative.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            PhotoLinkSection()
            if state?.source == "env" {
                Label("DEROT_SITE is set in the environment and overrides this.", systemImage: "info.circle").font(.caption)
            }
            if let e = error { Label(e, systemImage: "exclamationmark.triangle").foregroundStyle(Theme.err).font(.callout) }
            HStack {
                Text(state.map { $0.source == "none" ? "No site yet" : $0.path } ?? "")
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                Spacer()
                if saved { Label("Saved", systemImage: "checkmark").foregroundStyle(.secondary).font(.callout) }
                Button("Clear") { Task { await save(clear: true) } }.disabled(state?.source != "config")
                Button("Save") { Task { await save(clear: false) } }
                    .keyboardShortcut("s").buttonStyle(.borderedProminent).alachTint()
                    .disabled(Double(lat) == nil || Double(lon) == nil)
            }
        }
        .formStyle(.grouped)
        .task { await load() }
        .onChange(of: lat) { saved = false }
        .onChange(of: lon) { saved = false }
        .onChange(of: elev) { saved = false }
    }

    private func show(_ s: SiteState) {
        state = s
        lat = s.lat.map { String(format: "%g", $0) } ?? ""
        lon = s.lon.map { String(format: "%g", $0) } ?? ""
        elev = s.elevationM.map { String(format: "%g", $0) } ?? ""
    }

    private func load() async {
        do { show(try await app.service.getJSON("api/site")) } catch { self.error = error.localizedDescription }
    }

    private func save(clear: Bool) async {
        do {
            let body: [String: JSONValue] = clear ? ["clear": .bool(true)]
                : ["lat": .number(Double(lat) ?? 0), "lon": .number(Double(lon) ?? 0), "elevation_m": .number(Double(elev) ?? 0)]
            let s: SiteState = try await app.service.postJSON("api/site", body)
            show(s); error = nil; saved = true
            await app.capture.loadPlanets(force: true)
            await app.ephemeris.siteChanged()   // the planner shows the night at the new site at once
        } catch { self.error = error.localizedDescription }
    }
}

private func mm(_ v: Double) -> String { String(format: "%g mm", v) }

private struct SetupsPane: View {
    @Environment(AppModel.self) private var app
    @State private var sel: Int? = 0

    var body: some View {
        @Bindable var eq = app.equipment
        HStack(alignment: .top, spacing: 16) {
            VStack(spacing: 6) {
                List(selection: $sel) {
                    ForEach(Array(eq.setups.enumerated()), id: \.offset) { i, s in
                        HStack {
                            Text(s.name).lineLimit(1)
                            Spacer()
                            if s.name == eq.active { Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.astro) }
                        }
                        .tag(i)
                    }
                }
                .frame(width: 220)
                HStack {
                    Button {
                        guard let sc = eq.scopes.first, let cam = eq.cameras.first else { return }
                        eq.setups.append(EqSetup(name: eq.unique("New setup", in: eq.setups.map(\.name)), scope: sc.name,
                                                 camera: cam.name, barlow: 0, adc: false))
                        sel = eq.setups.count - 1
                    } label: { Image(systemName: "plus").accessibilityLabel("Add") }
                    .disabled(eq.scopes.isEmpty || eq.cameras.isEmpty)
                    .hint("Add a setup (needs a scope and a camera)")
                    Button {
                        guard let i = sel, eq.setups.indices.contains(i), eq.setups.count > 1 else { return }
                        let gone = eq.setups.remove(at: i)
                        if gone.name == eq.active { eq.active = eq.setups[0].name }
                        sel = 0
                    } label: { Image(systemName: "minus").accessibilityLabel("Remove") }
                    .disabled(eq.setups.count < 2)
                    Spacer()
                }
            }
            if let i = sel, eq.setups.indices.contains(i) {
                ScrollView { setupForm(i) }.frame(maxWidth: .infinity)
            } else {
                Text("Select a setup").foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    @ViewBuilder private func setupForm(_ i: Int) -> some View {
        @Bindable var eq = app.equipment
        let s = eq.setups[i]
        Form {
            Section {
                TextField("Name", text: Binding(get: { s.name }, set: { eq.renameSetup(i, to: $0) }))
                Picker("Scope", selection: $eq.setups[i].scope) { ForEach(eq.scopes, id: \.name) { Text($0.name).tag($0.name) } }
                Picker("Camera", selection: $eq.setups[i].camera) { ForEach(eq.cameras, id: \.name) { Text($0.name).tag($0.name) } }
                Toggle("Barlow", isOn: Binding(get: { s.barlow > 1 }, set: { eq.setups[i].barlow = $0 ? max(s.barlow, 2) : 0 }))
                if s.barlow > 1 {
                    LabeledContent("Magnification") {
                        HStack {
                            TextField("", value: $eq.setups[i].barlow, format: .number.precision(.fractionLength(0...3)))
                                .frame(width: 70).multilineTextAlignment(.trailing)
                            Text("×")
                            Stepper("", value: $eq.setups[i].barlow, in: 1.1...6, step: 0.1).labelsHidden()
                        }
                    }
                    .hint("The barlow's nominal factor; the real one depends on its distance to the sensor and is measured from your nights")
                }
                Toggle("ADC (atmospheric dispersion corrector)", isOn: $eq.setups[i].adc)
                HStack {
                    Spacer()
                    if s.name == eq.active {
                        Label("Active setup", systemImage: "checkmark.circle.fill").foregroundStyle(Theme.astro)
                    } else {
                        Button("Use this setup") { eq.active = s.name }
                    }
                }
            }
            if let o = eq.state?.optics[s.name], !eq.dirty {
                Section("Optics") {
                    LabeledContent("Effective focal length", value: String(format: "%.0f mm (f/%.1f)", o.eflMm, o.fRatio))
                    LabeledContent("Image scale", value: String(format: "%.4f\"/px", o.arcsecPerPx))
                    LabeledContent("Sampling", value: samplingText(o))
                    LabeledContent("Resolution", value: String(format: "Rayleigh %.2f\", Dawes %.2f\"", o.rayleighArcsec, o.dawesArcsec))
                    if let f = o.fovArcmin, f.count == 2 {
                        LabeledContent("Field of view", value: String(format: "%.1f′ × %.1f′", f[0], f[1]))
                    }
                    if let m = eq.state?.measured[s.name] ?? nil {
                        LabeledContent("Measured on your nights",
                                       value: String(format: "%.4f\"/px → barlow %.3f× (%d night%@)", m.arcsecPerPx, m.barlow,
                                                     m.nights, m.nights == 1 ? "" : "s"))
                    } else if o.barlow > 1 {
                        LabeledContent("Measured on your nights", value: "after the next session analysis")
                    }
                }
                if s.name == eq.active, let p = eq.planets {
                    Section("Planets now (\(p.time.replacingOccurrences(of: "T", with: " ")))") {
                        ForEach(p.planets, id: \.planet) { r in
                            LabeledContent(r.planet.capitalized, value: String(format: "%.1f\" = %.0f px", r.diameterArcsec, r.discPx))
                        }
                    }
                }
            } else if eq.dirty {
                Section("Optics") { Text("Save to see the optics.").foregroundStyle(.secondary) }
            }
        }
        .formStyle(.grouped)
    }

    private func samplingText(_ o: EqOptics) -> String {
        let word = ["under": "undersampled", "good": "good for planets", "over": "oversampled"][o.sampling] ?? o.sampling
        return String(format: "%@ (f/%.1f; Nyquist f/%.1f)", word, o.fRatio, o.nyquistFRatio)
    }
}

private struct ScopesPane: View {
    @Environment(AppModel.self) private var app
    @State private var sel: Int? = 0

    var body: some View {
        @Bindable var eq = app.equipment
        HStack(alignment: .top, spacing: 16) {
            VStack(spacing: 6) {
                List(selection: $sel) {
                    ForEach(Array(eq.scopes.enumerated()), id: \.offset) { i, s in Text(s.name).lineLimit(1).tag(i) }
                }
                .frame(width: 220)
                HStack {
                    Button {
                        eq.scopes.append(EqScope(name: eq.unique("New scope", in: eq.scopes.map(\.name)), apertureMm: 200,
                                                 focalMm: 2000, kind: "other", obstruction: nil))
                        sel = eq.scopes.count - 1
                    } label: { Image(systemName: "plus").accessibilityLabel("Add") }
                    Button {
                        guard let i = sel, eq.scopes.indices.contains(i) else { return }
                        eq.scopes.remove(at: i); sel = 0
                    } label: { Image(systemName: "minus").accessibilityLabel("Remove") }
                    .disabled(sel.map { i in eq.scopes.indices.contains(i) && eq.setups.contains { $0.scope == eq.scopes[i].name } } ?? true)
                    .hint("A scope used by a setup cannot be removed")
                    Spacer()
                }
            }
            if let i = sel, eq.scopes.indices.contains(i) {
                let s = eq.scopes[i]
                Form {
                    TextField("Name", text: Binding(get: { s.name }, set: { eq.renameScope(i, to: $0) }))
                    Picker("Type", selection: $eq.scopes[i].kind) {
                        ForEach(eq.state?.kinds ?? [s.kind], id: \.self) { Text(kindName($0)).tag($0) }
                    }
                    TextField("Aperture (mm)", value: $eq.scopes[i].apertureMm, format: .number)
                    TextField("Focal length (mm)", value: $eq.scopes[i].focalMm, format: .number)
                    LabeledContent("Focal ratio", value: String(format: "f/%.1f", s.focalMm / max(s.apertureMm, 1)))
                    TextField("Central obstruction (%)",
                              value: Binding(get: { s.obstruction.map { $0 * 100 } }, set: { eq.scopes[i].obstruction = $0.map { $0 / 100 } }),
                              format: .number, prompt: Text("unknown"))
                        .hint("Secondary mirror diameter / aperture. Collimate checks the donut's shadow against it.")
                }
                .formStyle(.grouped)
            }
        }
    }

    private func kindName(_ k: String) -> String {
        ["classical-cassegrain": "Classical Cassegrain", "ritchey-chretien": "Ritchey–Chrétien",
         "schmidt-cassegrain": "Schmidt–Cassegrain", "maksutov": "Maksutov", "newtonian": "Newtonian",
         "refractor": "Refractor", "other": "Other"][k] ?? k
    }
}

private struct CamerasPane: View {
    @Environment(AppModel.self) private var app
    @State private var sel: Int? = 0
    @State private var picking = false

    var body: some View {
        @Bindable var eq = app.equipment
        HStack(alignment: .top, spacing: 16) {
            VStack(spacing: 6) {
                List(selection: $sel) {
                    ForEach(Array(eq.cameras.enumerated()), id: \.offset) { i, c in Text(c.name).lineLimit(1).tag(i) }
                }
                .frame(width: 220)
                HStack {
                    Menu {
                        Button("From the catalog…") { picking = true }
                        let connected = app.capture.cameras.filter { !$0.simulated }
                        Section("Connected camera (exact values)") {
                            ForEach(connected) { c in Button(c.name) { sel = eq.addCamera(EqCamera(connected: c)) } }
                            if connected.isEmpty { Button("Find connected cameras") { Task { await app.capture.refresh() } } }
                        }
                        Divider()
                        Button("Custom camera") {
                            sel = eq.addCamera(EqCamera(name: "New camera", pixelUm: 2.9, widthPx: 1920, heightPx: 1080,
                                                        colour: "RGGB", bitDepth: 12))
                        }
                    } label: { Image(systemName: "plus").accessibilityLabel("Add") }
                    .menuIndicator(.hidden).fixedSize()
                    .hint("Add a camera: pick a model from the catalog, take it from the connected camera, or type it in")
                    Button {
                        guard let i = sel, eq.cameras.indices.contains(i) else { return }
                        eq.cameras.remove(at: i); sel = 0
                    } label: { Image(systemName: "minus").accessibilityLabel("Remove") }
                    .disabled(sel.map { i in eq.cameras.indices.contains(i) && eq.setups.contains { $0.camera == eq.cameras[i].name } } ?? true)
                    .hint("A camera used by a setup cannot be removed")
                    Spacer()
                }
            }
            if let i = sel, eq.cameras.indices.contains(i) {
                let c = eq.cameras[i]
                Form {
                    if let b = c.brand, let m = c.model {
                        LabeledContent("Model") { Text("\(b) \(m)") }
                    } else {
                        LabeledContent("Model") { Text("Custom").foregroundStyle(.secondary) }
                    }
                    if let d = c.differs(from: app.capture.cameras) {
                        Label(d, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(Theme.run)
                        Button("Use the connected camera's values") {
                            if let info = app.capture.cameras.first(where: { !$0.simulated && EqCamera.modelKey($0.model) == EqCamera.modelKey(c.model ?? "") }) {
                                let x = EqCamera(connected: info)
                                eq.cameras[i].pixelUm = x.pixelUm; eq.cameras[i].widthPx = x.widthPx; eq.cameras[i].heightPx = x.heightPx
                            }
                        }
                    }
                    TextField("Name", text: Binding(get: { c.name }, set: { eq.renameCamera(i, to: $0) }))
                    TextField("Pixel size (µm)", value: $eq.cameras[i].pixelUm, format: .number)
                    TextField("Sensor width (px)", value: $eq.cameras[i].widthPx, format: .number)
                    TextField("Sensor height (px)", value: $eq.cameras[i].heightPx, format: .number)
                    Picker("Colour", selection: $eq.cameras[i].colour) {
                        ForEach(eq.state?.colours ?? [c.colour], id: \.self) { Text($0 == "mono" ? "Mono" : "Colour, Bayer \($0)").tag($0) }
                    }
                    .hint("For reference: captures take their Bayer pattern from the capture log, the SER header or derot.toml [ingest] bayer")
                    Picker("Bit depth", selection: $eq.cameras[i].bitDepth) {
                        ForEach([8, 10, 12, 14, 16], id: \.self) { Text("\($0)-bit").tag($0) }
                    }
                }
                .formStyle(.grouped)
            }
        }
        .sheet(isPresented: $picking) {
            CameraCatalogPicker { picked in sel = eq.addCamera(picked.camera); picking = false } cancel: { picking = false }
        }
    }
}

/// Brand -> model picker over the camera catalog.
struct CameraCatalogPicker: View {
    @Environment(AppModel.self) private var app
    let pick: (EqCatalogCamera) -> Void
    let cancel: () -> Void
    @State private var brand = "ZWO"
    @State private var query = ""
    @State private var chosen: EqCatalogCamera.ID?

    var body: some View {
        let cat = app.equipment.catalog
        let q = query.lowercased().replacingOccurrences(of: " ", with: "")
        let rows = (cat?.cameras ?? []).filter {
            $0.brand == brand && (q.isEmpty || ($0.name + $0.sensor).lowercased().replacingOccurrences(of: " ", with: "").contains(q))
        }
        VStack(alignment: .leading, spacing: 10) {
            Text("Add a camera from the catalog").font(Theme.brand(17, .semibold))
            HStack {
                Picker("Brand", selection: $brand) { ForEach(cat?.brands ?? ["ZWO"], id: \.self) { Text($0).tag($0) } }
                    .pickerStyle(.segmented).labelsHidden()
                TextField("Search model or sensor", text: $query).textFieldStyle(.roundedBorder).frame(width: 200)
            }
            Table(rows, selection: $chosen) {
                TableColumn("Model", value: \.name)
                TableColumn("Sensor", value: \.sensor).width(90)
                TableColumn("Pixel") { Text(String(format: "%.2f µm", $0.pixelUm)).monospacedDigit() }.width(70)
                TableColumn("Sensor size") { Text("\($0.widthPx) × \($0.heightPx)").monospacedDigit() }.width(100)
                TableColumn("Colour") { Text($0.colour == "mono" ? "Mono" : "Colour") }.width(60)
            }
            .contextMenu(forSelectionType: EqCatalogCamera.ID.self) { _ in } primaryAction: { ids in
                if let id = ids.first, let c = rows.first(where: { $0.id == id }) { pick(c) }
            }
            Text("Sizes are nominal (makers report slightly different areas). With the camera plugged in, \"Connected camera\" gives exact values.")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { cancel() }.keyboardShortcut(.cancelAction)
                Button("Add") { if let c = rows.first(where: { $0.id == chosen }) { pick(c) } }
                    .keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent).alachTint().disabled(!rows.contains { $0.id == chosen })
            }
        }
        .padding(20)
        .frame(width: 640, height: 480)
        .task { await app.equipment.loadCatalog() }
    }
}
