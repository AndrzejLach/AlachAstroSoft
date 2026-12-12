import AppKit
import SwiftUI

/// Raw histogram per colour, log counts, with the 50–70 % target band for planets.
struct HistogramView: View {
    let hist: [[Int]]
    let peakPct: Double
    let saturatedPct: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Histogram").font(.caption.weight(.semibold))
                Spacer()
                Text(String(format: "peak %.0f %%", peakPct)).font(.caption.monospacedDigit())
                    .foregroundStyle(peakPct > 85 ? Theme.run : peakPct >= 50 && peakPct <= 70 ? Theme.astro : .secondary)
                if saturatedPct > 0.001 {
                    Text(String(format: "· %.2f %% clipped", saturatedPct)).font(.caption.monospacedDigit()).foregroundStyle(Theme.run)
                }
            }
            Canvas { ctx, size in
                let band = CGRect(x: size.width * 0.5, y: 0, width: size.width * 0.2, height: size.height)
                ctx.fill(Path(band), with: .color(Theme.astro.opacity(0.10)))
                let colours: [Color] = hist.count == 3 ? [.red, .green, Color(hex: 0x4F8BFF)] : [Theme.ink]
                let top = log(Double((hist.flatMap { $0.dropFirst(2) }.max() ?? 1) + 1))
                for (k, h) in hist.enumerated() {
                    var p = Path()
                    for (i, c) in h.enumerated() {
                        let x = size.width * CGFloat(i) / 255
                        let y = size.height * (1 - CGFloat(log(Double(c) + 1) / max(top, 1)))
                        if i == 0 { p.move(to: CGPoint(x: x, y: y)) } else { p.addLine(to: CGPoint(x: x, y: y)) }
                    }
                    ctx.stroke(p, with: .color(colours[k].opacity(0.85)), lineWidth: 1.2)
                }
                let px = size.width * CGFloat(peakPct / 100)
                var m = Path(); m.move(to: CGPoint(x: px, y: 0)); m.addLine(to: CGPoint(x: px, y: size.height))
                ctx.stroke(m, with: .color(Theme.run.opacity(0.8)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
            }
        }
        .help("Raw levels from the camera (before any display stretch). Planets: keep the peak in the shaded 50–70 % band")
    }
}
