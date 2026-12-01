import AppKit

/// Dev aid: `DEROT_SELFTEST=1 AlachAstroMac <scratch copy of a session>` drives the Measure
/// store end to end against the real service (edit → outline, accept → sidecars, auto-fit,
/// auto-measure job with progress, cancel), prints PASS/FAIL lines and quits.
/// It writes sidecars: never point it at testdata/ or original data.
@MainActor enum SelfTest {
    static func waitFor(_ secs: Double = 60, _ cond: @MainActor () -> Bool) async {
        let end = Date().addingTimeInterval(secs)
        while !cond() && Date() < end { try? await Task.sleep(for: .milliseconds(100)) }
    }

    static var ok = true
    static func check(_ c: Bool, _ what: String) {
        print((c ? "PASS " : "FAIL ") + what); fflush(stdout); ok = ok && c
    }

    static func run(_ app: AppModel) {
        let s = app.measure
        if let only = ProcessInfo.processInfo.environment["DEROT_SELFTEST_ONLY"] {
            Task {
                await waitFor { s.folder != nil && !s.frames.isEmpty }
                for (tab, test) in TabTests.all where tab.title.lowercased() == only {
                    app.select(tab)
                    await test(app, s.folder ?? "")
                }
                print(ok ? "SELFTEST OK" : "SELFTEST FAILED"); fflush(stdout)
                quit()
            }
            return
        }
        Task {
            await waitFor { s.outline != nil && s.image != nil }
            check(s.frames.count > 1 && s.outline != nil, "session loaded: \(s.frames.count) frames")

            let before = s.overlay!.limb[0]
            s.edit { $0.centerX += 3 }
            check(s.transformFor(s.overlay!) != nil, "local transform while the request is in flight")
            await waitFor(10) { s.overlay?.for == s.outline }
            let after = s.overlay!.limb[0]
            check(abs(after[0] - before[0] - 3) < 0.01 && abs(after[1] - before[1]) < 0.01,
                  "service overlay follows the edit (dx \(after[0] - before[0]))")
            check(s.isDirty, "edit kept as an unsaved draft")

            // the local similarity transform must match the service for rotation + radius too
            let o0 = s.overlay!
            s.edit { $0.rotationDeg += 7; $0.eqRadiusPx *= 1.05 }
            let local = s.transformFor(o0)!(o0.limb[40][0], o0.limb[40][1])
            await waitFor(10) { s.overlay?.for == s.outline }
            let exact = s.overlay!.limb[40]
            check(abs(local.0 - exact[0]) < 0.01 && abs(local.1 - exact[1]) < 0.01,
                  "local transform == service geometry (rotate + scale)")

            let first = s.selection!
            let edited = s.outline!
            await s.acceptAndNext()
            check(s.selection != first, "accept moves to the next frame")
            check(s.frames.first { $0.id == first }?.status == "manual", "accepted row is manual")
            let firstURL = URL(fileURLWithPath: first)
            let side = firstURL.deletingLastPathComponent().appendingPathComponent("measurements/\(firstURL.lastPathComponent).derot.json")
            let json = (try? JSONSerialization.jsonObject(with: Data(contentsOf: side))) as? [String: Any]
            check(abs((json?["center_x"] as? Double ?? 0) - edited.centerX) < 1e-9, "sidecar written with the edit")

            await waitFor { s.outline != nil }
            await s.autofitCurrent()
            check(s.outline != nil && s.outline == s.fitted && s.error == nil, "auto-fit this frame")

            s.showMoons = true
            await waitFor(10) { s.image != nil }
            check(s.error == nil, "moon-lift preview")
            s.showMoons = false

            Task { await s.autoMeasureAll() }
            await waitFor(10) { s.job != nil }
            await waitFor(5) { (s.job?.fraction ?? 0) > 0 }
            s.cancelJob()
            await waitFor(60) { s.job?.finished != nil || s.job == nil }
            check(s.job?.finished == "cancelled", "job cancelled (\(s.job?.finished ?? "none"))")
            await waitFor(10) { s.job == nil }

            Task { await s.autoMeasureAll() }
            await waitFor(10) { s.job != nil }
            var sawProgress = false
            let end = Date().addingTimeInterval(240)
            while s.job?.finished == nil && Date() < end {
                if (s.job?.fraction ?? 0) > 0 { sawProgress = true }
                try? await Task.sleep(for: .milliseconds(100))
            }
            check(sawProgress, "job progress streamed")
            check(s.job?.finished == "done", "auto-measure all: \(s.job?.text ?? "")")
            check(!s.frames.contains { $0.status == "unmeasured" }, "all rows measured after the job")

            let folder = s.folder ?? ""
            for (tab, test) in TabTests.all {
                app.select(tab)
                await test(app, folder)
            }
            print(ok ? "SELFTEST OK" : "SELFTEST FAILED"); fflush(stdout)
            quit()
        }
    }

    /// Terminate; in the clean-env release run AppKit sometimes drops a terminate requested from
    /// a task (the app then idles and the build waits forever), so exit after a grace period.
    static func quit() {
        NSApp.terminate(nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { exit(ok ? 0 : 1) }
    }
}
