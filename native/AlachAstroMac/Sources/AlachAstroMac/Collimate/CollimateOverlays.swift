import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

/// Offset, its direction and the noise, over the stage.
struct OffsetHUD: View {
    @Environment(CollimateStore.self) private var store

    var body: some View {
        if let c = store.state?.current {
            VStack(alignment: .leading, spacing: 2) {
                Text(String(format: "%.1f %%", c.magnitude * 100))
                    .font(Theme.brand(26, .semibold).monospacedDigit())
                HStack(spacing: 6) {
                    Text(directionWords(c.offX, c.offY))
                    if let se = c.se, se.isFinite { Text(String(format: "± %.1f %%", se * 100)).monospacedDigit() }
                    Text("· \(c.n) frames").foregroundStyle(.secondary)
                }
                .font(.caption)
            }
            .padding(.horizontal, 14).padding(.vertical, 8)
            .glassEffect(.regular, in: .rect(cornerRadius: 14))
            .help("Secondary shadow offset from the disc centre, as a fraction of the disc radius (average of the newest frames, ± standard error)")
        }
    }
}

/// The part of a captured window searched for the star (its preview), dashed.
struct AreaOverlay: View {
    let area: [Int]
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        Canvas { ctx, _ in
            let p0 = t.toView(Double(area[0]) - 0.5, Double(area[1]) - 0.5)
            let p1 = t.toView(Double(area[0] + area[2]) - 0.5, Double(area[1] + area[3]) - 0.5)
            ctx.stroke(Path(CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y)),
                       with: .color(Theme.astroOnPlate.opacity(0.55)), style: StrokeStyle(lineWidth: 1, dash: [6, 5]))
        }
        .allowsHitTesting(false)
        .help("Searched for the star: the capture program's preview (its panels are left out)")
    }
}

/// Fitted outer disc and shadow, and the offset arrow (5x).
struct DonutOverlay: View {
    let r: CollReading
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        Canvas { ctx, _ in
            func circle(_ x: Double, _ y: Double, _ rad: Double) -> Path {
                let p0 = t.toView(x - rad, y - rad), p1 = t.toView(x + rad, y + rad)
                return Path(ellipseIn: CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y))
            }
            ctx.stroke(circle(r.cx, r.cy, r.radius), with: .color(Theme.astroOnPlate.opacity(0.8)), lineWidth: 1.2)
            ctx.stroke(circle(r.sx, r.sy, r.shadowRadius), with: .color(TurnColor.counter.opacity(0.9)), lineWidth: 1.2)
            let c = t.toView(r.cx, r.cy)
            var cross = Path()
            cross.move(to: CGPoint(x: c.x - 6, y: c.y)); cross.addLine(to: CGPoint(x: c.x + 6, y: c.y))
            cross.move(to: CGPoint(x: c.x, y: c.y - 6)); cross.addLine(to: CGPoint(x: c.x, y: c.y + 6))
            ctx.stroke(cross, with: .color(Theme.astroOnPlate), lineWidth: 1)
            let k = min(5.0, 0.9 / max(r.magnitude, 1e-6))
            let tip = t.toView(r.cx + r.offX * r.radius * k, r.cy + r.offY * r.radius * k)
            var arrow = Path()
            arrow.move(to: c); arrow.addLine(to: tip)
            let ang = atan2(tip.y - c.y, tip.x - c.x)
            for s in [-1.0, 1.0] {
                arrow.move(to: tip)
                arrow.addLine(to: CGPoint(x: tip.x - 10 * cos(ang + s * 0.45), y: tip.y - 10 * sin(ang + s * 0.45)))
            }
            ctx.stroke(arrow, with: .color(Theme.runOnPlate), style: StrokeStyle(lineWidth: 2, lineCap: .round))
        }
    }
}

/// Drag a rectangle on the stage to choose the measured region of the live window.
struct RegionDragLayer: View {
    @Environment(CollimateStore.self) private var store
    @State private var start: CGPoint?
    @State private var end: CGPoint?

    var body: some View {
        ZStack {
            Color.black.opacity(0.25)
            if let a = start, let b = end {
                Rectangle()
                    .path(in: CGRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(a.x - b.x), height: abs(a.y - b.y)))
                    .stroke(Theme.runOnPlate, style: StrokeStyle(lineWidth: 1.5, dash: [5, 4]))
            }
            Text("Drag around the star").font(.callout).padding(8).glassEffect(.regular, in: .capsule)
                .frame(maxHeight: .infinity, alignment: .bottom).padding(.bottom, 60)
        }
        .contentShape(Rectangle())
        .gesture(DragGesture(minimumDistance: 3)
            .onChanged { v in start = v.startLocation; end = v.location }
            .onEnded { v in
                let a = store.camera.toImage(v.startLocation), b = store.camera.toImage(v.location)
                store.setRegion(from: a, to: b)
                start = nil; end = nil
            })
    }
}
