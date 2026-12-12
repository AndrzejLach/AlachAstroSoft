import AppKit
import SwiftUI

/// R/G/B/luminance curves on a sqrt count scale, with the clipped shares at both ends.
struct HistogramPanel: View {
    let h: ProcHistogram
    var original = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(original ? "Histogram · original" : "Histogram").font(Theme.brand(12, .semibold))
                Spacer()
                Text(String(format: "black %.2f %%  ·  white %.2f %%", h.clippedBlackPct, h.clippedWhitePct))
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(h.clippedWhitePct > 0.5 ? Theme.run : .secondary)
                    .help("Share of pixels clipped to black (luminance; mostly the sky) and to white (any channel; orange above 0.5 %)")
            }
            let series: [([Int], Color)] = [(h.r, Color(hex: 0xFF5A5F)), (h.g, Color(hex: 0x4CD964)), (h.b, Color(hex: 0x4A9DFF))]
                .compactMap { a, c in a.map { ($0, c) } } + [(h.l, Theme.ink)]
            let peak = sqrt(Double(series.flatMap { $0.0.dropFirst().dropLast() }.max() ?? 1))  // ends spike when clipped
            Canvas { ctx, size in
                for (i, (counts, color)) in series.enumerated() {
                    guard counts.count > 1 else { continue }
                    var p = Path()
                    for (k, c) in counts.enumerated() {
                        let x = size.width * CGFloat(k) / CGFloat(counts.count - 1)
                        let y = size.height * (1 - min(1, CGFloat(sqrt(Double(c)) / max(peak, 1))))
                        k == 0 ? p.move(to: CGPoint(x: x, y: y)) : p.addLine(to: CGPoint(x: x, y: y))
                    }
                    let isLum = i == series.count - 1
                    if isLum {
                        var fill = p
                        fill.addLine(to: CGPoint(x: size.width, y: size.height))
                        fill.addLine(to: CGPoint(x: 0, y: size.height))
                        fill.closeSubpath()
                        ctx.fill(fill, with: .color(color.opacity(0.12)))
                    }
                    ctx.stroke(p, with: .color(color.opacity(isLum ? 0.9 : 0.85)), lineWidth: isLum ? 1.4 : 1)
                }
            }
            .frame(height: 96)
        }
        .frame(width: 300)
        .padding(12)
        .glassEffect(.regular, in: RoundedRectangle(cornerRadius: 16))
    }
}
