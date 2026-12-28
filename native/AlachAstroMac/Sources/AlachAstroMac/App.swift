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
        let w = MainWindow(contentViewController: host(for: app.tab))
        // docs screenshots: draw as the active window even when another app has the focus
        w.drawsActive = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT"] != nil
        w.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        w.toolbarStyle = .unified
        w.setContentSize(NSSize(width: 1320, height: 820))
        w.center()
        w.setFrameAutosaveName("MainWindow")
        w.makeKeyAndOrderFront(nil)
        window = w
        app.onTabChange = { [weak self] t in self?.show(t) }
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
        if ProcessInfo.processInfo.environment["DEROT_TABBENCH"] != nil {
            TabBench.run(app, window: { [weak self] in self?.window }, forget: { [weak self] t in self?.forget(t) })
        }
        if let path = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT"] {
            Snapshot.schedule(to: path, app: app)
        }
    }

    /// One hosting controller per tab, made on the first visit and kept (TabRoot).
    private var hosts: [AppTab: NSHostingController<TabHost>] = [:]

    private func host(for tab: AppTab) -> NSHostingController<TabHost> {
        if let h = hosts[tab] { return h }
        let h = NSHostingController(rootView: TabHost(tab: tab, app: app))
        h.sceneBridgingOptions = [.toolbars, .title]
        // the window takes its content controller's size: give it the current one
        if let content = window?.contentView { h.view.frame = content.frame }
        hosts[tab] = h
        return h
    }

    /// Throw a tab's kept view away (TabBench's rebuild comparison); never the one in the window.
    func forget(_ tab: AppTab) {
        if let h = hosts[tab], window?.contentViewController !== h { hosts[tab] = nil }
    }

    /// Put a tab's kept view in the window (its toolbar and title come with it).
    private func show(_ tab: AppTab) {
        guard let w = window else { return }
        let h = host(for: tab)
        guard w.contentViewController !== h else { return }
        let frame = w.frame
        if let content = w.contentView { h.view.frame = content.frame }
        // a kept controller bridges its toolbar and title only when they change: off while away,
        // on again here, so the window takes this tab's (else it kept the last tab's)
        (w.contentViewController as? NSHostingController<TabHost>)?.sceneBridgingOptions = []
        w.contentViewController = h
        (h as? NSHostingController<TabHost>)?.sceneBridgingOptions = [.toolbars, .title]
        if w.frame != frame { w.setFrame(frame, display: true) }
        w.makeFirstResponder(nil)   // keys go to the new tab, not a field of the old one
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
                    Button("Open Session…") { delegate.app.openSession() }
                        .keyboardShortcut("o")
                    Menu("Open Recent Session") {
                        ForEach(delegate.app.session.recent, id: \.self) { r in
                            Button(URL(fileURLWithPath: r).lastPathComponent) { Task { await delegate.app.openSession(r) } }
                        }
                    }
                    Divider()
                    Button("Export Picture…") { Task { await delegate.app.process.exportImage() } }
                        .keyboardShortcut("e", modifiers: [.command, .shift])
                        .disabled(delegate.app.tab != .process || delegate.app.process.path == nil)
                    Button("Import WinJUPOS Measurements…") { Extras.importWinJUPOS(delegate.app) }
                }
                CommandGroup(before: .sidebar) {
                    ForEach(AppArea.allCases) { a in
                        Button(a.title) { delegate.app.select(area: a) }
                            .keyboardShortcut(KeyEquivalent(Character(String(a.rawValue + 1))), modifiers: [.command, .control])
                    }
                    Divider()
                    ForEach(AppTab.allCases) { t in
                        if let d = t.digit {
                            Button(t.title) { delegate.app.select(t) }.keyboardShortcut(KeyEquivalent(d), modifiers: .command)
                        } else {
                            Button(t.title) { delegate.app.select(t) }
                        }
                    }
                    Divider()
                }
                CommandGroup(replacing: .help) {
                    Button("AlachAstroSoft Help") { HelpWindow.show() }
                        .keyboardShortcut("?")
                    Button("Keyboard Shortcuts") { HelpWindow.show(page: "shortcuts") }
                    Button("Command Line Equivalents") { HelpWindow.show(page: "cli") }
                    Divider()
                    Button("Getting Started…") { delegate.app.showWelcome = true }
                }
            }
    }
}

/// A tab's root as the hosting controller's (nameable) view type.
struct TabHost: View {
    let tab: AppTab
    let app: AppModel
    var body: some View { TabRoot(tab: tab).environment(app).controlTint().frame(minWidth: 900, minHeight: 600) }
}

/// The app window. For screenshots it can draw as active (key) while another app is in front, so
/// controls show their real colours instead of the inactive grey.
final class MainWindow: NSWindow {
    var drawsActive = false
    override var isKeyWindow: Bool { drawsActive || super.isKeyWindow }
    override var isMainWindow: Bool { drawsActive || super.isMainWindow }
}
