import AppKit
import SwiftUI

struct SeeingPoint: Sendable, Equatable { let t: Date; let v: Double }

/// Sharpness of the planet over the last two minutes: peaks are moments of good seeing.
struct SeeingTrace: View {
    let points: [SeeingPoint]
    let now: (value: Double, best: Double)?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Seeing").font(.caption.weight(.semibold))
                Spacer()
                if let n = now, n.best > 0 {
                    let pct = n.value / n.best * 100
                    Text(String(format: "%.0f %% of the last minute's best", pct)).font(.caption.monospacedDigit())
                        .foregroundStyle(pct >= 90 ? Theme.astro : .secondary)
                }
            }
            Canvas { ctx, size in
                guard let last = points.last, points.count > 1 else { return }
                let vs = points.map(\.v), hi = vs.max() ?? 1, lo = vs.min() ?? 0
                let top = hi + (hi - lo) * 0.1, bottom = max(0, lo - (hi - lo) * 0.3), span = 120.0
                func yOf(_ v: Double) -> CGFloat { size.height * CGFloat(1 - (v - bottom) / max(top - bottom, 1e-6)) }
                var p = Path()
                for (i, pt) in points.enumerated() {
                    let x = size.width * CGFloat(1 - last.t.timeIntervalSince(pt.t) / span)
                    let y = yOf(pt.v)
                    if i == 0 { p.move(to: CGPoint(x: x, y: y)) } else { p.addLine(to: CGPoint(x: x, y: y)) }
                }
                ctx.stroke(p, with: .color(Theme.astro.opacity(0.85)), lineWidth: 1.2)
                if let n = now {
                    let y = yOf(n.best)
                    var m = Path(); m.move(to: CGPoint(x: 0, y: y)); m.addLine(to: CGPoint(x: size.width, y: y))
                    ctx.stroke(m, with: .color(Theme.astro.opacity(0.4)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
            }
        }
        .frame(width: 300)
        .help("Detail on the planet (Laplacian / brightness) over the last 2 minutes. Peaks = steady air; record when it rises. Dashed: the last minute's best")
    }
}
