import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

struct ScrewRow: View {
    let t: CollTurn
    let collimated: Bool

    var body: some View {
        HStack {
            Text(t.screw).font(Theme.brand(15, .semibold).monospaced()).frame(width: 22)
            Text(t.direction == "leave" ? "leave it" : t.label)
                .font(.callout.monospacedDigit())
                .foregroundStyle(t.direction == "leave" || collimated ? .secondary : TurnColor.of(t.turns))
            Spacer()
            if t.first && !collimated {
                Text("start here").font(.caption.weight(.semibold))
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(TurnColor.of(t.turns).opacity(0.2), in: .capsule)
            }
        }
    }
}

/// The primary cell seen from behind: screws A (top), B (lower left), C (lower right) with the
/// advised turn of each (amber = clockwise, blue = counter-clockwise).
struct CellDiagram: View {
    let advice: CollAdvice?
    var element: CollElement? = nil

    var body: some View {
        Canvas { ctx, size in
            let c = CGPoint(x: size.width / 2, y: size.height / 2)
            let rad = min(size.width, size.height) / 2 - 22
            ctx.stroke(Path(ellipseIn: CGRect(x: c.x - rad, y: c.y - rad, width: 2 * rad, height: 2 * rad)),
                       with: .color(.secondary.opacity(0.6)), lineWidth: 1.5)
            ctx.stroke(Path(ellipseIn: CGRect(x: c.x - rad * 0.33, y: c.y - rad * 0.33, width: rad * 0.66, height: rad * 0.66)),
                       with: .color(.secondary.opacity(0.3)), lineWidth: 1)
            for (i, az) in [90.0, 210.0, 330.0].enumerated() {
                let a = az * .pi / 180
                let p = CGPoint(x: c.x + rad * 0.78 * cos(a), y: c.y - rad * 0.78 * sin(a))
                let turn = advice?.turns[safe: i]
                let active = turn.map { $0.direction != "leave" && !(advice?.collimated ?? true) } ?? false
                let col = active ? TurnColor.of(turn!.turns) : Color.secondary
                ctx.fill(Path(ellipseIn: CGRect(x: p.x - 9, y: p.y - 9, width: 18, height: 18)), with: .color(col.opacity(active ? 0.9 : 0.35)))
                ctx.draw(Text(["A", "B", "C"][i]).font(.system(size: 11, weight: .bold, design: .monospaced)).foregroundStyle(.black), at: p)
                if active, let t = turn {
                    // an arc around the screw showing the turn direction and size (up to one turn)
                    let sweep = min(abs(t.turns), 1) * 2 * .pi
                    var arc = Path()
                    arc.addArc(center: p, radius: 15, startAngle: .radians(-.pi / 2),
                               endAngle: .radians(-.pi / 2 + (t.turns > 0 ? sweep : -sweep)), clockwise: t.turns < 0)
                    ctx.stroke(arc, with: .color(col), style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    let lbl = CGPoint(x: c.x + rad * 1.0 * cos(a), y: c.y - rad * 1.0 * sin(a) + (az == 90 ? -6 : 10))
                    ctx.draw(Text(t.label).font(.system(size: 10).monospacedDigit()).foregroundStyle(col), at: lbl)
                }
            }
            ctx.draw(Text(element?.diagram ?? "Primary cell seen from behind").font(.caption2).foregroundStyle(.secondary),
                     at: CGPoint(x: c.x, y: size.height - 6))
        }
        .help("\(element?.diagram ?? "The mirror cell seen from behind the telescope"). Mark your screws A (top), B, C going counter-clockwise as you see them; any labelling works if you keep it.")
    }
}

extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}
