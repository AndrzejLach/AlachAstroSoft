import CoreImage
import SwiftUI

enum AppTab: Int, CaseIterable, Identifiable {
    case capture, night, stack, measure, derotate, process, simulation, ephemeris, collimate
    var id: Int { rawValue }
    var title: String {
        switch self {
        case .capture: "Capture"
        case .night: "Night"
        case .stack: "Stack"
        case .measure: "Measure"
        case .derotate: "Derotate"
        case .process: "Process"
        case .simulation: "Simulation"
        case .ephemeris: "Ephemeris"
        case .collimate: "Collimate"
        }
    }
    /// SF Symbol for the compact tab switcher.
    var symbol: String {
        switch self {
        case .capture: "camera"
        case .night: "moon.stars"
        case .stack: "square.stack.3d.up"
        case .measure: "circle.dashed"
        case .derotate: "arrow.triangle.2.circlepath"
        case .process: "slider.horizontal.3"
        case .simulation: "square.split.2x1"
        case .ephemeris: "globe"
        case .collimate: "target"
        }
    }
}

/// App-wide state: the current tab and one store per tab (all share one service).
@MainActor @Observable
final class AppModel {
    let service: DerotService
    var tab: AppTab = .measure { didSet { if tab != oldValue { onTabChange?(tab) } } }
    /// The window shows the new tab's (kept) view: set by the AppDelegate.
    @ObservationIgnored var onTabChange: ((AppTab) -> Void)?
    let measure: MeasureStore
    let ephemeris: EphemerisStore
    let night: NightStore
    let stack: StackStore
    let derotate: DerotateStore
    let process: ProcessStore
    let simulation: SimulationStore
    let collimate: CollimateStore
    let equipment: EquipmentStore
    let capture: CaptureStore
    let adc: AdcStore
    let uvir: UvirStore   // Venus UV + IR: filters, ghost, colour (shared by Measure and Derotate)
    /// Bumped to open Settings -> Equipment from code (snapshots, "set up your equipment" links).
    var settingsRequest = 0
    /// Settings tab to show (setups, scopes, cameras, site).
    var settingsTab = "setups"

    func openSettings(_ tab: String) {
        settingsTab = tab
        settingsRequest += 1
    }

    /// The Getting Started sheet: on the first launch (not in self-tests or snapshots) or from the app menu.
    var showWelcome = false

    static var automated: Bool {
        ProcessInfo.processInfo.environment.keys.contains { $0 == "DEROT_SELFTEST" || $0.hasPrefix("DEROT_SNAPSHOT") || $0.hasPrefix("DEROT_TABBENCH") }
    }

    func welcomeIfFirstLaunch() {
        if !Self.automated && !UserDefaults.standard.bool(forKey: "welcomeDone") { showWelcome = true }
    }

    func finishWelcome() {
        UserDefaults.standard.set(true, forKey: "welcomeDone")
        showWelcome = false
    }
    /// The main window's width (AppDelegate follows resizes): the tab switcher adapts to it so it
    /// never ends up in the toolbar's overflow menu.
    var windowWidth: CGFloat = 1320

    /// Red-on-black display for the observing site (keeps dark adaptation).
    var nightVision = false { didSet { NightVision.apply(nightVision) } }

    init(service: DerotService) {
        self.service = service
        measure = MeasureStore(service: service)
        ephemeris = EphemerisStore(service: service)
        night = NightStore(service: service)
        stack = StackStore(service: service)
        derotate = DerotateStore(service: service)
        process = ProcessStore(service: service)
        simulation = SimulationStore(service: service)
        collimate = CollimateStore(service: service)
        equipment = EquipmentStore(service: service)
        capture = CaptureStore(service: service)
        collimate.capture = capture
        capture.equipment = equipment
        adc = AdcStore(service: service)
        uvir = UvirStore(service: service)
        adc.capture = capture
        adc.equipment = equipment
        tab = AppTab.allCases[0]   // a new app always opens on the first tab
    }

    /// The filter table closed: chips and the Derotate tab's colour / map follow the new tags.
    func uvirSheetClosed() async {
        await uvir.refresh(tab == .derotate ? derotate.folder : measure.folder)
        derotate.uvirRoot = uvir.tagged ? uvir.root : nil
    }

    func select(_ t: AppTab) {
        tab = t
        UserDefaults.standard.set(t.rawValue, forKey: "tab")
    }
}

/// One tab's whole view (split view, toolbar, inspector) in its own hosting controller. The
/// AppDelegate builds it the first time the tab is shown and keeps it, swapping only the window's
/// content: rebuilding a tab's split view and bridged toolbar on every switch cost ~0.4 s
/// (docs/design/performance.md). A tab out of the window gets no keys, toolbar or title, and its
/// `.task`s stop, as before; its view state (inspector open, scroll, zoom) is kept.
struct TabRoot: View {
    let tab: AppTab
    @Environment(AppModel.self) private var app
    @Environment(\.openSettings) private var openSettings

    private var shown: Bool { app.tab == tab }

    var body: some View {
        Group {
            switch tab {
            case .capture: CaptureView().environment(app.capture).environment(app.adc)
            case .night: NightView().environment(app.night)
            case .stack: StackView().environment(app.stack)
            case .measure: MeasureView().environment(app.measure)
            case .derotate: DerotateView().environment(app.derotate)
            case .process: ProcessView().environment(app.process)
            case .simulation: SimulationView().environment(app.simulation)
            case .ephemeris: EphemerisView().environment(app.ephemeris)
            case .collimate: CollimateView().environment(app.collimate).environment(app.capture)
            }
        }
        // rebuilt when the tab switcher's style changes: AppKit does not bring an item back from the
        // ">>" overflow when it gets narrower (a window shrunk 1800 -> 1320 px in one step kept the
        // switcher hidden)
        .id(TabPicker.style(for: app.windowWidth))
        // app-wide sheets and requests: only the tab in the window acts on them
        .onChange(of: app.settingsRequest) { if shown { openSettings() } }
        .sheet(isPresented: Binding(get: { shown && app.showWelcome }, set: { app.showWelcome = $0 })) {
            WelcomeSheet().environment(app)
        }
        .sheet(isPresented: Binding(get: { shown && app.uvir.showFilters }, set: { app.uvir.showFilters = $0 }),
               onDismiss: { Task { await app.uvirSheetClosed() } }) {
            FiltersSheet().environment(app.uvir)
        }
        .task { app.welcomeIfFirstLaunch() }
    }
}

/// The tab switcher every tab puts in the toolbar's centre. It adapts to the window's width so the
/// toolbar never pushes it into the ">>" overflow menu (2026-12-07: with the sidebar and the
/// inspector open, the 8 labelled segments + setup menu did not fit even at 1320 px and the whole
/// switcher disappeared): labels, then symbols, then one pop-up menu.
struct TabPicker: View {
    @Environment(AppModel.self) private var app

    enum Style { case labels, symbols, menu }

    /// Window widths from snapshots of the busiest toolbars (Capture, Derotate) with the sidebar and
    /// inspector open (out/compare/toolbar/probe).
    static func style(for width: CGFloat) -> Style {
        if let forced = ProcessInfo.processInfo.environment["DEROT_TABS_STYLE"] {   // snapshots/tests
            switch forced { case "labels": return .labels; case "symbols": return .symbols; case "menu": return .menu; default: break }
        }
        return width >= labelsWidth ? .labels : width >= symbolsWidth ? .symbols : .menu
    }
    static let labelsWidth: CGFloat = 1640   // below it the labelled segments went to ">>" (Capture, Derotate)
    static let symbolsWidth: CGFloat = 1000  // symbols fit with the tab's own buttons down to ~1040

    var body: some View {
        let selection = Binding(get: { app.tab }, set: { app.select($0) })
        HStack(spacing: 10) {
            switch Self.style(for: app.windowWidth) {
            case .labels:
                Picker("Tab", selection: selection) {
                    ForEach(AppTab.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .fixedSize()
                .help("⌘1–⌘9")
                SetupMenu()
            case .symbols:
                Picker("Tab", selection: selection) {
                    ForEach(AppTab.allCases) { t in
                        Image(systemName: t.symbol).accessibilityLabel(t.title).help("\(t.title) (⌘\(t.rawValue + 1))").tag(t)
                    }
                }
                .pickerStyle(.segmented)
                .fixedSize()
                .help("\(app.tab.title) · ⌘1–⌘9: " + AppTab.allCases.map(\.title).joined(separator: ", "))
                SetupMenu(compact: true)
            case .menu:
                Picker("Tab", selection: selection) {
                    ForEach(AppTab.allCases) { t in Text(t.title).tag(t) }   // the closed menu shows the name
                }
                .pickerStyle(.menu)
                .labelsHidden()
                .fixedSize()
                .help("Switch tab (⌘1–⌘9)")
                SetupMenu(compact: true)
            }
        }
    }
}

/// A system slider that snaps to `step` without tick marks. On macOS 26 `Slider(value:in:step:)`
/// draws one mark per step and lays them all out whenever its tab is built: the reference slider's
/// 1001 marks and Gain's 601 took ~68 % of the main thread on tab switches (docs/design/performance.md).
/// Never give a system Slider a `step:`; use this.
struct SteppedSlider<Label: View>: View {
    @Binding var value: Double
    let range: ClosedRange<Double>
    let step: Double
    var onEditingChanged: (Bool) -> Void
    var label: () -> Label

    init(value: Binding<Double>, range: ClosedRange<Double>, step: Double,
         @ViewBuilder label: @escaping () -> Label = { EmptyView() },
         onEditingChanged: @escaping (Bool) -> Void = { _ in }) {
        _value = value
        self.range = range
        self.step = step
        self.label = label
        self.onEditingChanged = onEditingChanged
    }

    private func snap(_ x: Double) -> Double {
        let c = min(max(x, range.lowerBound), range.upperBound)
        guard step > 0 else { return c }
        return min(((c - range.lowerBound) / step).rounded() * step + range.lowerBound, range.upperBound)
    }

    var body: some View {
        Slider(value: Binding(get: { value }, set: { value = snap($0) }), in: range,
               label: label, onEditingChanged: onEditingChanged)
    }
}

/// Small helpers shared by the tabs.
func chooseFolder(prompt: String = "Open") -> String? {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.prompt = prompt
    return panel.runModal() == .OK ? panel.url?.path : nil
}

func chooseFile(prompt: String = "Open", types: [String]) -> String? {
    let panel = NSOpenPanel()
    panel.canChooseFiles = true
    panel.canChooseDirectories = false
    panel.allowedContentTypes = types.compactMap { .init(filenameExtension: $0) }
    panel.prompt = prompt
    return panel.runModal() == .OK ? panel.url?.path : nil
}

func chooseSave(name: String, types: [String]) -> String? {
    let panel = NSSavePanel()
    panel.nameFieldStringValue = name
    panel.allowedContentTypes = types.compactMap { .init(filenameExtension: $0) }
    return panel.runModal() == .OK ? panel.url?.path : nil
}

/// A glass banner for errors over any stage; tap to dismiss.
struct ErrorBanner: View {
    let text: String
    var dismiss: () -> Void

    var body: some View {
        Label(text, systemImage: "exclamationmark.triangle")
            .font(.callout)
            .lineLimit(3)
            .padding(.horizontal, 14).padding(.vertical, 8)
            .glassEffect(.regular.tint(Theme.run.opacity(0.35)), in: .capsule)
            .padding(.top, 12)
            .onTapGesture(perform: dismiss)
    }
}

/// Night vision: a red-on-black colour matrix on every window's frame view (content, toolbar and
/// glass alike), so the whole app keeps the observer's dark adaptation.
@MainActor enum NightVision {
    static func apply(_ on: Bool) {
        for w in NSApp.windows where w.title != SimulatorWindow.title {   // the practice camera stays true
            guard let frame = w.contentView?.superview else { continue }
            frame.wantsLayer = true
            frame.contentFilters = on ? [filter()] : []
        }
    }

    private static func filter() -> CIFilter {
        let f = CIFilter(name: "CIColorMatrix")!
        f.setDefaults()
        let lum = CIVector(x: 0.3, y: 0.59, z: 0.11, w: 0)  // luminance -> mostly red
        f.setValue(CIVector(x: 0.3 * 0.9, y: 0.59 * 0.9, z: 0.11 * 0.9, w: 0), forKey: "inputRVector")
        f.setValue(CIVector(x: lum.x * 0.05, y: lum.y * 0.05, z: lum.z * 0.05, w: 0), forKey: "inputGVector")
        f.setValue(CIVector(x: lum.x * 0.03, y: lum.y * 0.03, z: lum.z * 0.03, w: 0), forKey: "inputBVector")
        return f
    }
}
