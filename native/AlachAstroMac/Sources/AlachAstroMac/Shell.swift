import AppKit
import CoreImage
import SwiftUI

/// The app's views, in three areas (docs/design/ux-audit.md, phase 2): Process is the night's
/// pipeline (Night is its guided front door), Observe the telescope side, Explore the results.
/// The raw values give ⌘1–⌘9 (Ephemeris has none) and are stored (start tab), so append only.
enum AppTab: Int, CaseIterable, Identifiable {
    case night, stack, measure, derotate, process, capture, collimate, maps, simulation, ephemeris
    var id: Int { rawValue }
    var title: String {
        switch self {
        case .capture: "Camera"
        case .night: "Session"
        case .stack: "Stack"
        case .measure: "Measure"
        case .derotate: "Derotate"
        case .process: "Process"
        case .simulation: "Simulation"
        case .ephemeris: "Ephemeris"
        case .collimate: "Collimate"
        case .maps: "Maps"
        }
    }
    /// The old tab names snapshots and scripts use (DEROT_SNAPSHOT_TAB=capture).
    var key: String { self == .capture ? "capture" : self == .night ? "night" : title.lowercased() }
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
        case .ephemeris: "moon.stars"
        case .collimate: "target"
        case .maps: "globe.europe.africa"
        }
    }
    /// Under the name in the second row (Observe / Explore; Night shows each step's state instead).
    var blurb: String {
        switch self {
        case .capture: "live, record, focus, ADC"
        case .collimate: "star test"
        case .maps: "maps and globe"
        case .simulation: "image vs model"
        case .ephemeris: "night planner, tables"
        case .night: "whole night"
        case .stack: "captures to stacks"
        case .measure: "fit the outline"
        case .derotate: "combine stacks"
        case .process: "sharpen and colour"
        }
    }
    var area: AppArea {
        switch self {
        case .night, .stack, .measure, .derotate, .process: .process
        case .capture, .collimate: .observe
        case .maps, .simulation, .ephemeris: .explore
        }
    }
    /// ⌘ + digit in the View menu (Ephemeris: none).
    var digit: Character? { rawValue < 9 ? Character(String(rawValue + 1)) : nil }
    /// A step of the night's pipeline (the step bar shows these).
    var isStep: Bool { area == .process }
}

enum AppArea: Int, CaseIterable, Identifiable {
    case observe, process, explore
    var id: Int { rawValue }
    var title: String { switch self { case .observe: "Observe"; case .process: "Develop"; case .explore: "Explore" } }
    var symbol: String { switch self { case .observe: "scope"; case .process: "moon.stars"; case .explore: "globe.europe.africa" } }
    var tabs: [AppTab] { AppTab.allCases.filter { $0.area == self } }
    var help: String {
        switch self {
        case .observe: "At the telescope: camera, focus, ADC, collimation"
        case .process: "A night's files: stack, measure, derotate, process"
        case .explore: "Results: maps and globes, simulation, ephemeris"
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
    let session: SessionStore   // the night all steps work on, and where each step stands
    let uvir: UvirStore   // Venus UV + IR: filters, ghost, colour (shared by Measure and Derotate)
    /// Bumped to open Settings -> Equipment from code (snapshots, "set up your equipment" links).
    var settingsRequest = 0
    /// Settings tab to show (setups, scopes, cameras, site).
    var settingsTab = "setups"

    func openSettings(_ tab: String) {
        settingsTab = tab
        settingsRequest += 1
    }

    /// Where the app opens (Getting Started asks; the owner's rule "open on the first tab" is the default).
    var startTab: AppTab = AppTab(rawValue: UserDefaults.standard.object(forKey: "startTab") as? Int ?? 0) ?? .night {
        didSet { UserDefaults.standard.set(startTab.rawValue, forKey: "startTab") }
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
        session = SessionStore(service: service)
        ephemeris.sessionRoot = { [weak session] in session?.root }
        simulation.sessionRoot = { [weak session] in session?.root }
        JobCenter.shared.service = service
        JobCenter.shared.onFinish = { [weak session] _ in Task { await session?.refresh() } }
        adc.capture = capture
        adc.equipment = equipment
        tab = Self.automated ? AppTab.allCases[0] : startTab   // first tab, or where Getting Started said
    }

    /// The filter table closed: chips and the Derotate tab's colour / map follow the new tags.
    func uvirSheetClosed() async {
        await uvir.refresh(tab == .derotate ? derotate.folder : measure.folder)
        derotate.uvirRoot = uvir.tagged ? uvir.root : nil
    }

    func select(_ t: AppTab) {
        tab = t
        lastTab[t.area] = t
    }

    /// The tab last shown in each area: switching area returns there.
    var lastTab: [AppArea: AppTab] = [.observe: .capture, .process: .night, .explore: .maps]

    func select(area: AppArea) {
        select(lastTab[area] ?? area.tabs[0])
    }

    /// File → Open Session… (⌘O): the night every step works on.
    func openSession() {
        guard let f = chooseSession() else { return }
        Task { await openSession(f) }
    }

    func openSession(_ path: String) async {
        await session.open(path)
        if !tab.isStep { select(.night) }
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
            case .maps: MapsView().environment(app.derotate)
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

/// The switcher every tab puts in the toolbar's centre: the three areas (always labelled), the
/// views of Observe and Explore (the step bar under the toolbar moves through the night's steps),
/// running jobs and the setup menu. It adapts to the window's width so the toolbar never pushes it
/// into the ">>" overflow menu (2026-12-07): labels, then symbols, then one pop-up menu.
struct TabPicker: View {
    @Environment(AppModel.self) private var app

    enum Style { case labels, symbols, menu }

    static func style(for width: CGFloat) -> Style {
        if let forced = ProcessInfo.processInfo.environment["DEROT_TABS_STYLE"] {   // snapshots/tests
            switch forced { case "labels": return .labels; case "symbols": return .symbols; case "menu": return .menu; default: break }
        }
        return width >= labelsWidth ? .labels : width >= symbolsWidth ? .symbols : .menu
    }
    static let labelsWidth: CGFloat = 1240   // 3 areas + 2-3 labelled views + setup name
    static let symbolsWidth: CGFloat = 960

    var body: some View {
        let style = Self.style(for: app.windowWidth)
        HStack(spacing: 10) {
            if style == .menu {
                Picker("View", selection: Binding(get: { app.tab }, set: { app.select($0) })) {
                    ForEach(AppArea.allCases) { a in
                        Section(a.title) { ForEach(a.tabs) { t in Text(t.title).tag(t) } }
                    }
                }
                .pickerStyle(.menu).labelsHidden().fixedSize()
                .hint("Switch view (⌘1–⌘9)")
            } else {
                Picker("Area", selection: Binding(get: { app.tab.area }, set: { app.select(area: $0) })) {
                    ForEach(AppArea.allCases) { a in Text(a.title).tag(a).help(a.help) }
                }
                .pickerStyle(.segmented).fixedSize()
                .hint("⌃⌘1 Observe · ⌃⌘2 Develop · ⌃⌘3 Explore")
                // the views of an area are in the second row under the toolbar (AreaBar), for every area
            }
            ActivityButton()
            SetupMenu(compact: style != .labels)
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

/// A night's folder, or one SER/AVI capture (its folder becomes the session, Stack selects it).
func chooseSession() -> String? {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = true
    panel.allowedContentTypes = [.folder] + captureExtensions.compactMap { .init(filenameExtension: $0) }
    panel.prompt = "Open Session"
    return panel.runModal() == .OK ? panel.url?.path : nil
}

let captureExtensions = ["ser", "avi"]

func isCapture(_ url: URL) -> Bool { captureExtensions.contains(url.pathExtension.lowercased()) }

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
            .glassEffect(.regular.tint(Theme.err.opacity(0.35)), in: .capsule)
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


/// Simple | Advanced at the top of an inspector (ux-audit phase 4). Each tab remembers its own
/// choice (@AppStorage "advanced.<tab>"); Simple shows what most nights need.
struct InspectorMode: View {
    @Binding var advanced: Bool

    var body: some View {
        Section {
            Picker("Options", selection: $advanced) {
                Text("Simple").tag(false)
                Text("Advanced").tag(true)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .hint("Simple: what most nights need. Advanced: every option.")
        }
    }
}

/// One layout on every tab (owner, 2026-12-12): the list on the left and the inspector on the right
/// open at the same widths whichever view is shown.
enum Columns {
    static let sidebar: (min: CGFloat, ideal: CGFloat) = (240, 280)
    static let inspector: (min: CGFloat, ideal: CGFloat, max: CGFloat) = (320, 360, 520)
}

extension View {
    func sidebarColumn() -> some View {
        navigationSplitViewColumnWidth(min: Columns.sidebar.min, ideal: Columns.sidebar.ideal)
    }
    func inspectorColumn() -> some View {
        inspectorColumnWidth(min: Columns.inspector.min, ideal: Columns.inspector.ideal, max: Columns.inspector.max)
    }
}

// MARK: - hints

/// A quicker, nicer tooltip than `.help` (owner, 2026-12-12): after 0.3 s over the view a small card with a
/// title and an explanation appears under it, in a borderless panel that never takes clicks or focus.
/// Works in toolbars and inspectors alike; any click, key or leaving the view hides it.
extension View {
    func hint(_ title: String?, _ text: String) -> some View {
        modifier(HintModifier(title: title, text: text))
    }
    func hint(_ text: String) -> some View {
        modifier(HintModifier(title: nil, text: text))
    }
}

private final class HintAnchorBox { weak var view: NSView? }

private struct HintAnchor: NSViewRepresentable {
    let box: HintAnchorBox
    func makeNSView(context: Context) -> NSView { let v = NSView(); box.view = v; return v }
    func updateNSView(_ nsView: NSView, context: Context) { box.view = nsView }
}

private struct HintModifier: ViewModifier {
    let title: String?
    let text: String
    @State private var box = HintAnchorBox()
    @State private var pending: Task<Void, Never>?

    func body(content: Content) -> some View {
        content
            .background(HintAnchor(box: box).allowsHitTesting(false))
            .onHover { inside in
                pending?.cancel()
                guard inside, !text.isEmpty else { HintPanel.shared.hide(); return }
                pending = Task { @MainActor in
                    try? await Task.sleep(for: .milliseconds(300))
                    guard !Task.isCancelled, let v = box.view, let w = v.window, w.isVisible else { return }
                    let r = w.convertToScreen(v.convert(v.bounds, to: nil))
                    HintPanel.shared.show(title: title, text: text, under: r, on: w.screen)
                }
            }
            .onDisappear { pending?.cancel(); HintPanel.shared.hide() }
            .accessibilityHint(text)
    }
}

struct HintCard: View {
    let title: String?
    let text: String
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let title { Text(title).font(Theme.brand(12, .semibold)).foregroundStyle(Theme.ink) }
            Text(text).font(Theme.brand(11.5)).foregroundStyle(Theme.ink.opacity(0.78))
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: 280, alignment: .leading)
        .padding(.horizontal, 12).padding(.vertical, 9)
        .background(Theme.panel, in: .rect(cornerRadius: 9))
        .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(Theme.line))
        .padding(8)   // room for the shadow inside the panel
    }
}

@MainActor final class HintPanel {
    static let shared = HintPanel()
    private var panel: NSPanel?
    private var monitor: Any?

    func show(title: String?, text: String, under anchor: NSRect, on screen: NSScreen?) {
        let host = NSHostingView(rootView: HintCard(title: title, text: text))
        let size = host.fittingSize
        let p = panel ?? {
            let p = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = true
            p.level = .popUpMenu
            p.ignoresMouseEvents = true
            p.hidesOnDeactivate = true
            p.isReleasedWhenClosed = false
            panel = p
            return p
        }()
        p.appearance = NSApp.effectiveAppearance
        p.contentView = host
        let visible = (screen ?? NSScreen.main)?.visibleFrame ?? .infinite
        var origin = NSPoint(x: anchor.midX - size.width / 2, y: anchor.minY - size.height + 4)
        if origin.y < visible.minY { origin.y = anchor.maxY - 4 }   // no room below: above
        origin.x = min(max(origin.x, visible.minX + 4), visible.maxX - size.width - 4)
        p.setFrame(NSRect(origin: origin, size: size), display: true)
        p.orderFront(nil)
        if monitor == nil {
            monitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .keyDown, .scrollWheel]) { e in
                HintPanel.shared.hide(); return e
            }
        }
    }

    func hide() {
        panel?.orderOut(nil)
        if let m = monitor { NSEvent.removeMonitor(m); monitor = nil }
    }
}
