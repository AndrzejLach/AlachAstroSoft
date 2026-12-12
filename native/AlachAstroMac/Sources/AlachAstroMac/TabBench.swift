import AppKit

/// Tab-switch timing (docs/design/performance.md):
/// `DEROT_TABBENCH=<rounds> AlachAstroSoft <session folder>` switches through every tab `rounds`
/// times (default 3), and prints for each switch the main-thread time until the new tab is laid out
/// and drawn, then one line per tab: the first visit (the tab is built) and the median of the later
/// ones (the kept tab). `DEROT_TABBENCH_REBUILD=1` throws each tab away before it is shown again,
/// as before 2026-12-08, for comparison. Quits when done.
///
/// Regression guard (performance step 6, run by scripts/build_native_app.sh): `DEROT_TABBENCH_BUDGET=<ms>`
/// checks every tab's fastest later visit against the budget (a slow view or slider costs every visit, while
/// machine noise rarely hits all of them) and `DEROT_TABBENCH_FIRST_BUDGET=<ms>` (optional) its first visit;
/// it prints `TABBENCH OK` or one `TABBENCH SLOW` line per tab over budget and then exits with status 3.
@MainActor enum TabBench {
    static func run(_ app: AppModel, window: @escaping @MainActor () -> NSWindow?, forget: @escaping @MainActor (AppTab) -> Void) {
        let env = ProcessInfo.processInfo.environment
        let rounds = max(Int(env["DEROT_TABBENCH"] ?? "") ?? 3, 1)
        let rebuild = env["DEROT_TABBENCH_REBUILD"] == "1"
        // A bench measures the app, not macOS power saving: when the window is covered or the app is in the
        // background (a build left running behind other windows), App Nap starts throttling the main run loop
        // after ~30 s and every switch reads 650-1200 ms (2026-12-12). The activity keeps it off while measuring.
        let activity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiated, .latencyCritical, .idleSystemSleepDisabled],
            reason: "Tab-switch timing (DEROT_TABBENCH)")
        Task {
            defer { ProcessInfo.processInfo.endActivity(activity) }
            await SelfTest.waitFor(30) { app.measure.folder == nil || !app.measure.frames.isEmpty }
            try? await Task.sleep(for: .seconds(2))
            var times: [AppTab: [Double]] = [:]
            // never the tab already shown first, so every switch is a real one
            let order: [AppTab] = [.measure, .derotate, .capture, .stack, .process, .simulation, .night, .ephemeris, .collimate, .maps]
            for r in 0..<rounds {
                for tab in order {
                    if tab == app.tab { app.select(.ephemeris == tab ? .night : .ephemeris); try? await Task.sleep(for: .seconds(1)) }
                    if rebuild { forget(tab) }
                    // measure what the user sees: a hidden or covered window (the build running behind other
                    // windows) draws differently, 20-40 ms slower per switch here; bring it back first
                    if let w = window(), !w.occlusionState.contains(.visible) {
                        NSApp.unhide(nil)
                        w.orderFrontRegardless()
                        try? await Task.sleep(for: .milliseconds(500))
                    }
                    let t0 = CACurrentMediaTime()
                    app.select(tab)
                    if let w = window() {
                        w.contentView?.layoutSubtreeIfNeeded()
                        w.displayIfNeeded()
                    }
                    // and whatever SwiftUI left for this turn of the run loop
                    await withCheckedContinuation { c in DispatchQueue.main.async { c.resume() } }
                    let ms = (CACurrentMediaTime() - t0) * 1000
                    times[tab, default: []].append(ms)
                    let seen = window()?.occlusionState.contains(.visible) ?? false
                    print(String(format: "TABBENCH round %d %@ %.0f ms%@", r + 1, tab.title, ms, seen ? "" : " (window not visible)"))
                    fflush(stdout)
                    if env["DEROT_TABBENCH_TOOLBAR"] == "1", let w = window() {   // what the window shows
                        let items = (w.toolbar?.items ?? []).map { $0.label.isEmpty ? $0.itemIdentifier.rawValue : $0.label }
                        print("TABBAR \(tab.title) | title \(w.title) | \(w.subtitle) | \(items.joined(separator: ", "))")
                    }
                    try? await Task.sleep(for: .milliseconds(1500))   // its loads settle, not counted
                }
            }
            let budget = Double(env["DEROT_TABBENCH_BUDGET"] ?? "")
            let firstBudget = Double(env["DEROT_TABBENCH_FIRST_BUDGET"] ?? "")
            var slow: [String] = []
            for tab in order {
                let t = times[tab] ?? []
                let later = t.dropFirst().sorted()
                let median = later.isEmpty ? .nan : later[later.count / 2]
                print(String(format: "TABBENCH %@: first %.0f ms, again %.0f ms (median of %d, best %.0f)",
                             tab.title, t.first ?? .nan, median, later.count, later.first ?? .nan))
                if let b = budget, let best = later.first, best > b {
                    slow.append(String(format: "TABBENCH SLOW %@: again %.0f ms > %.0f ms", tab.title, best, b))
                }
                if let b = firstBudget, let first = t.first, first > b {
                    slow.append(String(format: "TABBENCH SLOW %@: first visit %.0f ms > %.0f ms", tab.title, first, b))
                }
            }
            if budget != nil || firstBudget != nil {
                print(slow.isEmpty ? "TABBENCH OK" : slow.joined(separator: "\n"))
            }
            fflush(stdout)
            if !slow.isEmpty { exit(3) }
            NSApp.terminate(nil)
        }
    }
}
