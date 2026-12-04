import CoreImage
import SwiftUI

enum AppTab: Int, CaseIterable, Identifiable {
    case capture, night, stack, measure, derotate, process, ephemeris, collimate
    var id: Int { rawValue }
    var title: String {
        switch self {
        case .capture: "Capture"
        case .night: "Night"
        case .stack: "Stack"
        case .measure: "Measure"
        case .derotate: "Derotate"
        case .process: "Process"
        case .ephemeris: "Ephemeris"
        case .collimate: "Collimate"
        }
    }
}

/// App-wide state: the current tab and one store per tab (all share one service).
@MainActor @Observable
final class AppModel {
    let service: DerotService
    var tab: AppTab = .measure
    let measure: MeasureStore
    let ephemeris: EphemerisStore
    let night: NightStore
    let stack: StackStore
    let derotate: DerotateStore
    let process: ProcessStore
    let collimate: CollimateStore
    let equipment: EquipmentStore
    let capture: CaptureStore
    let adc: AdcStore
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
        ProcessInfo.processInfo.environment.keys.contains { $0 == "DEROT_SELFTEST" || $0.hasPrefix("DEROT_SNAPSHOT") }
    }

    func welcomeIfFirstLaunch() {
        if !Self.automated && !UserDefaults.standard.bool(forKey: "welcomeDone") { showWelcome = true }
    }

    func finishWelcome() {
        UserDefaults.standard.set(true, forKey: "welcomeDone")
        showWelcome = false
    }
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
        collimate = CollimateStore(service: service)
        equipment = EquipmentStore(service: service)
        capture = CaptureStore(service: service)
        collimate.capture = capture
        capture.equipment = equipment
        adc = AdcStore(service: service)
        adc.capture = capture
        adc.equipment = equipment
        tab = AppTab.allCases[0]   // a new app always opens on the first tab
    }

    func select(_ t: AppTab) {
        tab = t
        UserDefaults.standard.set(t.rawValue, forKey: "tab")
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.openSettings) private var openSettings

    var body: some View {
        Group {
            switch app.tab {
            case .capture: CaptureView().environment(app.capture).environment(app.adc)
            case .night: NightView().environment(app.night)
            case .stack: StackView().environment(app.stack)
            case .measure: MeasureView().environment(app.measure)
            case .derotate: DerotateView().environment(app.derotate)
            case .process: ProcessView().environment(app.process)
            case .ephemeris: EphemerisView().environment(app.ephemeris)
            case .collimate: CollimateView().environment(app.collimate).environment(app.capture)
            }
        }
        .id(app.tab)  // each tab brings its own split view, toolbar and inspector
        .onChange(of: app.settingsRequest) { openSettings() }
        .sheet(isPresented: Binding(get: { app.showWelcome }, set: { app.showWelcome = $0 })) {
            WelcomeSheet().environment(app)
        }
        .task { app.welcomeIfFirstLaunch() }
    }
}

/// The segmented tab switcher every tab puts in the toolbar's centre.
struct TabPicker: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        HStack(spacing: 10) {
            Picker("Tab", selection: Binding(get: { app.tab }, set: { app.select($0) })) {
                ForEach(AppTab.allCases) { Text($0.title).tag($0) }
            }
            .pickerStyle(.segmented)
            .fixedSize()
            .help("⌘1–⌘8")
            SetupMenu()
        }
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
