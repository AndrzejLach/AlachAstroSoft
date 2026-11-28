import SwiftUI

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

    init(id: String = "", title: String) { self.id = id; self.title = title }
    var running: Bool { finished == nil }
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
                    .foregroundStyle(job.finished == "done" ? Theme.astro : Theme.run)
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(job.title).font(Theme.brand(13, .semibold))
                Text(job.text).font(.caption).foregroundStyle(.secondary).lineLimit(1)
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
    }
}
