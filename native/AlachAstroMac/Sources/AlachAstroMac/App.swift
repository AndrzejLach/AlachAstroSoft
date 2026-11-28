import AppKit
import SwiftUI

extension Color {
    /// Alach design system accent ("astro" teal) and prediction colour ("run" orange).
    static let astro = Color(red: 0x33 / 255, green: 0xD1 / 255, blue: 0xC1 / 255)
    static let run = Color(red: 1.0, green: 0xA6 / 255, blue: 0x2B / 255)
}

/// The main window is created by AppKit and hosts SwiftUI (toolbar + title bridged).
/// A SwiftUI `Window`/`WindowGroup` scene was not reliably presented when the app is
/// launched in the background (macOS 26 cooperative activation), so we own the window.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let store = SessionStore()
    var window: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)  // also when run as a bare SwiftPM executable
        let host = NSHostingController(
            rootView: ContentView()
                .environment(store)
                .frame(minWidth: 900, minHeight: 560))
        host.sceneBridgingOptions = [.toolbars, .title]
        let w = NSWindow(contentViewController: host)
        w.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        w.toolbarStyle = .unified
        w.setContentSize(NSSize(width: 1240, height: 780))
        w.center()
        w.setFrameAutosaveName("MainWindow")
        w.makeKeyAndOrderFront(nil)
        window = w
        NSApp.activate()

        let args = CommandLine.arguments.dropFirst().filter { !$0.hasPrefix("-") }
        if let f = args.first ?? UserDefaults.standard.string(forKey: "lastFolder") {
            Task { await store.open(f) }
        }
        if let path = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT"] {
            Snapshot.schedule(to: path)
        }
    }

    func applicationWillTerminate(_ notification: Notification) { store.service.stop() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct AlachAstroMacApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate

    var body: some Scene {
        Settings { EmptyView() }
            .commands {
                CommandGroup(after: .newItem) {
                    Button("Open Session…") { delegate.store.chooseFolder() }
                        .keyboardShortcut("o")
                }
            }
    }
}
