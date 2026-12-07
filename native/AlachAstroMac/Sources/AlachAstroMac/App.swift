import AppKit
import SwiftUI

/// The main window is created by AppKit and hosts SwiftUI (toolbar + title bridged).
/// A SwiftUI `Window`/`WindowGroup` scene was not reliably presented when the app is
/// launched in the background (macOS 26 cooperative activation), so we own the window.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let service = DerotService()
    lazy var app = AppModel(service: service)
    var measure: MeasureStore { app.measure }
    var window: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)  // also when run as a bare SwiftPM executable
        // tool tips explain every tool and control: show them after 0.25 s instead of ~1.5 s
        UserDefaults.standard.set(250, forKey: "NSInitialToolTipDelay")
        Theme.registerFonts()
        Theme.installAccent()   // AppKit controls in the app's accent, not system blue
        let host = NSHostingController(
            rootView: RootView()
                .environment(app)
                .frame(minWidth: 900, minHeight: 600))
        host.sceneBridgingOptions = [.toolbars, .title]
        let w = MainWindow(contentViewController: host)
        // docs screenshots: draw as the active window even when another app has the focus
        w.drawsActive = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT"] != nil
        w.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        w.toolbarStyle = .unified
        w.setContentSize(NSSize(width: 1320, height: 820))
        w.center()
        w.setFrameAutosaveName("MainWindow")
        w.makeKeyAndOrderFront(nil)
        window = w
        // the tab switcher adapts to the window's width (TabPicker.style)
        app.windowWidth = w.frame.width
        NotificationCenter.default.addObserver(forName: NSWindow.didResizeNotification, object: w, queue: .main) { [weak self] n in
            guard let win = n.object as? NSWindow else { return }
            let width = win.frame.width
            MainActor.assumeIsolated { self?.app.windowWidth = width }
        }
        NSApp.activate()

        // start empty: only a folder given on the command line is opened (no last/placeholder session)
        let args = CommandLine.arguments.dropFirst().filter { !$0.hasPrefix("-") }
        if let f = args.first {
            Task { await measure.open(f) }
        }
        if ProcessInfo.processInfo.environment["DEROT_SELFTEST"] == "1" { SelfTest.run(app) }
        if let path = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT"] {
            Snapshot.schedule(to: path, app: app)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        app.capture.controller?.stop()   // hand the camera back to the system
        service.stop()
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct AlachAstroMacApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate

    var body: some Scene {
        Settings { EquipmentSettings().environment(delegate.app) }
            .commands {
                CommandGroup(after: .appSettings) {
                    Button("Getting Started…") { delegate.app.showWelcome = true }
                }
                CommandGroup(after: .newItem) {
                    Button("Open Session…") { delegate.measure.chooseFolder() }
                        .keyboardShortcut("o")
                }
                CommandMenu("View") {
                    ForEach(AppTab.allCases) { t in
                        Button(t.title) { delegate.app.select(t) }
                            .keyboardShortcut(KeyEquivalent(Character(String(t.rawValue + 1))), modifiers: .command)
                    }
                }
            }
    }
}

/// The app window. For screenshots it can draw as active (key) while another app is in front, so
/// controls show their real colours instead of the inactive grey.
final class MainWindow: NSWindow {
    var drawsActive = false
    override var isKeyWindow: Bool { drawsActive || super.isKeyWindow }
    override var isMainWindow: Bool { drawsActive || super.isMainWindow }
}
