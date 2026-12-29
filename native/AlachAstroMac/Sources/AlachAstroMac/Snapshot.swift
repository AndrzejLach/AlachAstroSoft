import AppKit
import ScreenCaptureKit
import SwiftUI

/// Dev aid for docs screenshots:
///   DEROT_SNAPSHOT=out.png [DEROT_SNAPSHOT_SIZE=1320x820] [DEROT_SNAPSHOT_DARK=1|0] [DEROT_SNAPSHOT_DELAY=8]
///   [DEROT_SNAPSHOT_SESSION=<folder>] [DEROT_SNAPSHOT_TAB=night|measure|derotate|process|simulation|ephemeris] [DEROT_SNAPSHOT_SIM_OUTLINES=1] [DEROT_SNAPSHOT_SIM_MODE=side|blink|swipe|overlay] [DEROT_SNAPSHOT_SIM_BLEND=0-1] [DEROT_SNAPSHOT_SIM_ON=image|simulation|both] [DEROT_SNAPSHOT_SIM_ZOOM=3] [DEROT_SNAPSHOT_ROW=n] (select frame n) [DEROT_SNAPSHOT_EDIT=1] (nudge the outline: unsaved state)
///   ephemeris: [DEROT_SNAPSHOT_EPHEM=planner|nights|planets|table] [DEROT_SNAPSHOT_DISC_LINES=axis,grid,orbits,stars] [DEROT_SNAPSHOT_TIMELINE=altitude|moons] [DEROT_SNAPSHOT_PLANET=jupiter] [DEROT_SNAPSHOT_SITE=lat,lon] [DEROT_SNAPSHOT_NIGHT=2027-01-18] [DEROT_SNAPSHOT_MOMENT=2027-01-18T22:00:00] [DEROT_SNAPSHOT_ORIENT=axis|sky|camera] [DEROT_SNAPSHOT_DISC_ZOOM=0.35] [DEROT_SNAPSHOT_LIVE_MIN=40] (live globe)
///   simulation of a moment (no image): DEROT_SNAPSHOT_SIM_MOMENT=jupiter,2026-01-18T20:47:00[,axis|sky|camera]
///   [DEROT_SNAPSHOT_JOB=1] (start Auto-measure all: progress HUD; writes sidecars)
///   [DEROT_SNAPSHOT_SETTINGS=1] (Settings -> Equipment window) [DEROT_SNAPSHOT_WELCOME=1] (Getting Started sheet)
///   Collimate: [DEROT_SNAPSHOT_RUN=1] (probes) [DEROT_SNAPSHOT_NV=1] [DEROT_SNAPSHOT_LIVE=<app>] (capture that app's window)
/// Captures this app's own window with ScreenCaptureKit (`SCShareableContent.currentProcess`,
/// which needs no Screen Recording permission), so Liquid Glass renders exactly as on screen,
/// then quits. `cacheDisplay` is only the fallback on a locked screen: it does not render glass/backdrop layers.
@MainActor enum Snapshot {
    static func schedule(to path: String, app: AppModel) {
        let store = app.measure
        let env = ProcessInfo.processInfo.environment
        if env["DEROT_SNAPSHOT_DARK"] == "1" { NSApp.appearance = NSAppearance(named: .darkAqua) }
        if env["DEROT_SNAPSHOT_DARK"] == "0" { NSApp.appearance = NSAppearance(named: .aqua) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            guard let w = NSApp.windows.first(where: { $0.isVisible }) else { return }
            let dims = (env["DEROT_SNAPSHOT_SIZE"] ?? "1320x820").split(separator: "x").compactMap { Double($0) }
            if dims.count == 2 {
                w.setFrame(NSRect(x: 80, y: 80, width: dims[0], height: dims[1]), display: true)
            }
        }
        if env["DEROT_SNAPSHOT_WELCOME"] == "1" {
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { app.showWelcome = true }
        }
        if env["DEROT_SNAPSHOT_SETTINGS"] == "1" {   // Settings -> Equipment instead of the main window
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
                app.openSettings(env["DEROT_SNAPSHOT_SETTINGS_TAB"] ?? "setups")
            }
        }
        if let f = env["DEROT_SNAPSHOT_SESSION"] {   // open a night as the session (⌘O), e.g. for the Session view
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { Task { await app.session.open(f) } }
        }
        if let t = env["DEROT_SNAPSHOT_TAB"], let tab = AppTab.allCases.first(where: { $0.key == t }) {
            app.select(tab)
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { Task { await TabDemo.prepare(tab, app: app, env: env) } }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) {
            if let n = Int(env["DEROT_SNAPSHOT_ROW"] ?? ""), n < store.frames.count {
                store.selection = store.frames[n].id
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) {
            store.camera.fit(store.planetRect)
            if env["DEROT_SNAPSHOT_JOB"] == "1" { Task { await store.autoMeasureAll() } }
            if env["DEROT_SNAPSHOT_EDIT"] == "1" {
                store.edit { $0.centerX += 2.5; $0.rotationDeg += 1.5 }
            }
        }
        let delay = Double(env["DEROT_SNAPSHOT_DELAY"] ?? "8") ?? 8
        // AppKit draws the accent only in the key window: bring the window forward before the capture so
        // before/after sets are comparable (ux-audit-2 O3). macOS may still refuse while another app is in use.
        DispatchQueue.main.asyncAfter(deadline: .now() + max(delay - 1.5, 0.5)) {
            NSRunningApplication.current.activate(options: [.activateAllWindows])
            NSApp.windows.first(where: { $0.isVisible && $0.toolbar != nil })?.makeKeyAndOrderFront(nil)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
            Task { @MainActor in
                do {
                    try await capture(to: path)
                } catch {
                    FileHandle.standardError.write(Data("snapshot failed: \(error)\n".utf8))
                    drawn(to: path)
                    if env["DEROT_SNAPSHOT_TAB"] == "ephemeris" { await panels(app, to: path) }
                }
                NSApp.terminate(nil)
            }
        }
    }

    /// When the screen cannot be captured (locked): the window draws itself, without glass.
    private static func drawn(to path: String) {
        guard let w = NSApp.windows.first(where: { $0.isVisible && $0.toolbar != nil }), let v = w.contentView?.superview ?? w.contentView,
              let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return }
        v.cacheDisplay(in: v.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
        FileHandle.standardError.write(Data("snapshot: drawn by the window itself (no glass)\n".utf8))
    }

    /// The Ephemeris side panels on plain ground: they are glass, which the window cannot draw itself.
    private static func panels(_ app: AppModel, to path: String) async {
        for (name, view) in [("inspector", AnyView(MomentInspector())), ("sidebar", AnyView(PlannerSidebar()))] {
            let host = NSHostingView(rootView: view.environment(app.ephemeris).environment(app).background(Theme.bg))
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 320, height: 1500), styleMask: .borderless, backing: .buffered, defer: false)
            w.isReleasedWhenClosed = false
            w.contentView = host
            w.orderFrontRegardless()
            try? await Task.sleep(for: .seconds(1))
            if let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) {
                host.cacheDisplay(in: host.bounds, to: rep)
                try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path.replacingOccurrences(of: ".png", with: "-\(name).png")))
            }
            w.close()
        }
    }

    /// DEROT_SNAPSHOT_FRAMES=1: the widths of the window, its content and every split pane.
    private static func frames() {
        guard ProcessInfo.processInfo.environment["DEROT_SNAPSHOT_FRAMES"] == "1",
              let w = NSApp.windows.first(where: { $0.isVisible && $0.toolbar != nil }), let v = w.contentView else { return }
        var out = "frames: window \(Int(w.frame.width)), content \(v.frame), fitting \(v.fittingSize)\n"
        func walk(_ n: NSView, _ depth: Int) {
            if let s = n as? NSSplitView {
                let items = (s.delegate as? NSSplitViewController)?.splitViewItems ?? []
                out += "frames: split at \(s.convert(s.bounds, to: nil)): " + s.arrangedSubviews.map { "\(Int($0.frame.minX))+\(Int($0.frame.width))" }.joined(separator: " ")
                    + " min " + items.map { "\(Int($0.minimumThickness))" }.joined(separator: " ")
                    + " fitting " + s.arrangedSubviews.map { "\(Int($0.fittingSize.width))" }.joined(separator: " ") + "\n"
            }
            n.subviews.forEach { walk($0, depth + 1) }
        }
        walk(v, 0)
        FileHandle.standardError.write(Data(out.utf8))
    }

    private static func capture(to path: String) async throws {
        frames()
        let content = try await SCShareableContent.currentProcess
        FileHandle.standardError.write(Data("snapshot: sc windows \(content.windows.map { ($0.windowID, $0.frame) }), app \(NSApp.windows.map { ($0.windowNumber, $0.isVisible) })\n".utf8))
        let settings = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT_SETTINGS"] == "1"
        let main = NSApp.windows.first(where: { $0.isVisible && $0.title != SimulatorWindow.title && $0.toolbar != nil })
        let welcome = ProcessInfo.processInfo.environment["DEROT_SNAPSHOT_WELCOME"] == "1"
            || ProcessInfo.processInfo.environment["DEROT_SNAPSHOT_COMBINE"] != nil   // a sheet
        let shown = welcome ? (main?.attachedSheet ?? main)
            : settings ? NSApp.windows.first(where: { $0.isVisible && $0 != main && $0.title != SimulatorWindow.title }) : main
        guard let num = (shown ?? NSApp.windows.first(where: { $0.isVisible }))?.windowNumber,
              let win = content.windows.first(where: { Int($0.windowID) == num }) ?? content.windows.first
        else { throw CocoaError(.fileNoSuchFile) }
        let filter = SCContentFilter(desktopIndependentWindow: win)
        let cfg = SCStreamConfiguration()
        cfg.width = Int(filter.contentRect.width * CGFloat(filter.pointPixelScale))
        cfg.height = Int(filter.contentRect.height * CGFloat(filter.pointPixelScale))
        cfg.showsCursor = false
        cfg.ignoreShadowsSingleWindow = false
        let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
        let rep = NSBitmapImageRep(cgImage: img)
        try rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
}
