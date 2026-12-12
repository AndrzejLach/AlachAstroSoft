import AppKit
import SwiftUI

/// The PSF the deconvolution uses: enlarged kernel, source (which moon), size and shape; the
/// tool tip lists every moon looked at and why it was or was not used.
struct PsfPreview: View {
    @Environment(ProcessStore.self) private var store

    var body: some View {
        if let i = store.psfInfo {
            HStack(alignment: .top, spacing: 12) {
                Group {
                    if let img = store.psfImage { Image(nsImage: img).interpolation(.none).resizable() }
                    else { Color.black }
                }
                .frame(width: 64, height: 64)
                .clipShape(RoundedRectangle(cornerRadius: 6))
                VStack(alignment: .leading, spacing: 3) {
                    Text(title(i)).font(.callout.weight(.semibold))
                    Text(String(format: "FWHM %.1f px · elongation %.2f", i.fwhmPx, i.ellipticity)
                         + (i.snr > 0 ? String(format: " · S/N %.0f", i.snr) : ""))
                        .font(.caption).foregroundStyle(.secondary).monospacedDigit()
                    if i.perChannel { Text("one PSF per colour channel").font(.caption).foregroundStyle(.secondary) }
                    if !i.note.isEmpty { Text(i.note).font(.caption).foregroundStyle(Theme.run) }
                }
                Spacer(minLength: 0)
            }
            .hint(details(i))
        }
    }

    private func title(_ i: PsfInfo) -> String {
        switch i.source {
        case "moon":
            let on = "Measured on " + i.moons.joined(separator: " + ")
            if let n = i.stacks, n > 0 { return on + " in \(n) stack" + (n == 1 ? "" : "s") }
            return on
        case "file": return "From the PSF image"
        case "moffat": return "Moffat PSF"
        default: return "Gaussian PSF"
        }
    }

    private func details(_ i: PsfInfo) -> String {
        if i.candidates.isEmpty { return "The kernel deconvolution uses (square-root stretch, so the wings show)." }
        if (i.stacks ?? 0) > 0 || i.candidates.count > 8 {
            // derotated image: one line per moon and verdict, with how many stacks
            var order: [String] = []
            var count: [String: Int] = [:]
            for c in i.candidates {
                let key = "\(c.name): " + (c.why.map { $0.replacingOccurrences(of: #"\(S/N \d+.*\)|\(.*px.*\)"#, with: "", options: .regularExpression).trimmingCharacters(in: .whitespaces) } ?? "used")
                if count[key] == nil { order.append(key) }
                count[key, default: 0] += 1
            }
            return "Moons in the source stacks (co-added with the stacking weights):\n"
                + order.map { "• \($0) (\(count[$0]!)×)" }.joined(separator: "\n")
        }
        return "Moons looked at:\n" + i.candidates.map { c in
            "• \(c.name): " + (c.why ?? "used" + (c.snr.map { String(format: " (S/N %.0f)", $0) } ?? ""))
        }.joined(separator: "\n")
    }
}
