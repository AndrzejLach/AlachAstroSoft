import AppKit
import SwiftUI
import UserNotifications

/// A running (or just finished) service job, followed over SSE.
@MainActor @Observable
final class JobState {
    var id: String
    let title: String
    var text = "Starting…"
    var fraction: Double?
    var finished: String?   // terminal kind
    var result: JobResult?
    var raw: JSONValue?     // the terminal event's result, undecoded

    let started = Date()
    var ended: Date?

    init(id: String = "", title: String) { self.id = id; self.title = title }
    var running: Bool { finished == nil }

    /// "1:23 elapsed · about 2 min left" (left only once a tenth is done).
    func timing(now: Date = Date()) -> String {
        let el = (ended ?? now).timeIntervalSince(started)
        var t = Self.clock(el)
        if running, let f = fraction, f > 0.1, f < 1 { t += " · about \(Self.roughly(el * (1 - f) / f)) left" }
        return t
    }

    static func clock(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }
    static func roughly(_ s: Double) -> String { s < 60 ? "\(max(5, Int(s / 5) * 5)) s" : "\(Int((s / 60).rounded())) min" }
}

/// Glass progress capsule with a cancel button.
struct JobProgressView: View {
    let job: JobState
    var cancel: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            if job.finished == nil {
                if let f = job.fraction {
                    ProgressView(value: f).frame(width: 140).tint(Theme.astro)
                } else {
                    ProgressView().controlSize(.small)
                }
            } else {
                Image(systemName: job.finished == "done" ? "checkmark.circle.fill" : "xmark.octagon.fill")
                    .foregroundStyle(job.finished == "done" ? Theme.astro : job.finished == "cancelled" ? Color.secondary : Theme.err)
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(job.title).font(Theme.brand(13, .semibold))
                Text(job.text).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                TimelineView(.periodic(from: .now, by: 1)) { ctx in
                    Text(job.timing(now: ctx.date)).font(.caption2.monospacedDigit()).foregroundStyle(.tertiary)
                }
            }
            .frame(minWidth: 180, alignment: .leading)
            if job.finished == nil {
                Button("Cancel", systemImage: "xmark", action: cancel)
                    .labelStyle(.iconOnly)
                    .buttonStyle(.glass)
                    .help("Cancel")
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .glassEffect(.regular, in: .capsule)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(job.title): \(job.text)")
        .accessibilityValue(job.fraction.map { "\(Int($0 * 100)) percent" } ?? "")
    }
}

/// Every service job of the app, whichever tab started it (DerotService.runJob registers them):
/// the toolbar's activity button, the Dock badge, and a notification when a long job ends while
/// the app is in the background (docs/design/ux-audit.md F7).
@MainActor @Observable
final class JobCenter {
    static let shared = JobCenter()
    var jobs: [JobState] = []
    @ObservationIgnored var service: DerotService?
    @ObservationIgnored var onFinish: ((JobState) -> Void)?
    @ObservationIgnored private var asked = false

    var running: [JobState] { jobs.filter(\.running) }

    func started(_ j: JobState) {
        jobs.removeAll { $0 === j }
        jobs.insert(j, at: 0)
        jobs = Array(jobs.prefix(10))
        updateDock()
    }

    func finished(_ j: JobState) {
        j.ended = Date()
        updateDock()
        onFinish?(j)
        let long = j.ended!.timeIntervalSince(j.started) > 20
        if long && !NSApp.isActive && !AppModel.automated { notify(j) }
    }

    func cancel(_ j: JobState) {
        guard j.running, !j.id.isEmpty, let s = service else { return }
        Task { try? await s.cancelJob(j.id) }
    }

    private func updateDock() {
        let n = running.count
        NSApp.dockTile.badgeLabel = n > 0 ? "\(n)" : nil
    }

    private func notify(_ j: JobState) {
        NSApp.requestUserAttention(.informationalRequest)
        let c = UNUserNotificationCenter.current()
        let send = {
            let content = UNMutableNotificationContent()
            content.title = j.finished == "done" ? "\(j.title) finished" : j.finished == "cancelled" ? "\(j.title) cancelled" : "\(j.title) failed"
            content.body = j.text
            c.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        }
        if asked { send(); return }
        asked = true
        c.requestAuthorization(options: [.alert, .sound]) { ok, _ in if ok { send() } }
    }
}

/// Toolbar: a spinner while jobs run (any tab); the popover lists them with Cancel.
struct ActivityButton: View {
    @State private var shown = false

    var body: some View {
        let center = JobCenter.shared
        if !center.jobs.isEmpty {
            Button { shown.toggle() } label: {
                if center.running.isEmpty {
                    Label("Jobs", systemImage: "checkmark.circle")
                } else {
                    Label("\(center.running.count) running", systemImage: "hourglass")
                        .symbolEffect(.pulse, options: .repeating)
                }
            }
            .help(center.running.isEmpty ? "Recent jobs" : "\(center.running.count) job(s) running: \(center.running.map(\.title).joined(separator: ", "))")
            .popover(isPresented: $shown, arrowEdge: .bottom) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("Jobs").font(.headline)
                    ForEach(center.jobs, id: \.started) { j in
                        JobProgressView(job: j) { center.cancel(j) }
                    }
                    if center.running.isEmpty {
                        Button("Clear") { center.jobs = []; shown = false }.controlSize(.small)
                    }
                }
                .padding(14)
                .frame(width: 380)
            }
        }
    }
}
