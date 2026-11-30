import SwiftUI

enum AppTab: Int, CaseIterable, Identifiable {
    case night, stack, measure, derotate, process, ephemeris
    var id: Int { rawValue }
    var title: String {
        switch self {
        case .night: "Night"
        case .stack: "Stack"
        case .measure: "Measure"
        case .derotate: "Derotate"
        case .process: "Process"
        case .ephemeris: "Ephemeris"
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

    init(service: DerotService) {
        self.service = service
        measure = MeasureStore(service: service)
        ephemeris = EphemerisStore(service: service)
        night = NightStore(service: service)
        stack = StackStore(service: service)
        derotate = DerotateStore(service: service)
        process = ProcessStore(service: service)
        tab = AppTab.allCases[0]   // a new app always opens on the first tab
    }

    func select(_ t: AppTab) {
        tab = t
        UserDefaults.standard.set(t.rawValue, forKey: "tab")
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        Group {
            switch app.tab {
            case .night: NightView().environment(app.night)
            case .stack: StackView().environment(app.stack)
            case .measure: MeasureView().environment(app.measure)
            case .derotate: DerotateView().environment(app.derotate)
            case .process: ProcessView().environment(app.process)
            case .ephemeris: EphemerisView().environment(app.ephemeris)
            }
        }
        .id(app.tab)  // each tab brings its own split view, toolbar and inspector
    }
}

/// The segmented tab switcher every tab puts in the toolbar's centre.
struct TabPicker: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        Picker("Tab", selection: Binding(get: { app.tab }, set: { app.select($0) })) {
            ForEach(AppTab.allCases) { Text($0.title).tag($0) }
        }
        .pickerStyle(.segmented)
        .fixedSize()
        .help("⌘1–⌘6")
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
