import AppKit
import SwiftUI

/// The simulation drawn over the stage's image, optionally only past a divider (swipe).
struct SimPicture: View {
    let image: NSImage
    let size: CGSize
    let xform: StageXform
    var clip: Double?
    var horizontal = false

    var body: some View {
        let img = Image(nsImage: image).interpolation(.high)   // a rendered picture, maybe finer than the image
        Canvas { ctx, canvas in
            let r = CGRect(origin: xform.offset, size: CGSize(width: size.width * xform.scale, height: size.height * xform.scale))
            if let c = clip {
                let v = xform.toView(horizontal ? 0 : c - 0.5, horizontal ? c - 0.5 : 0)
                let keep = horizontal
                    ? CGRect(x: 0, y: v.y, width: canvas.width, height: max(0, canvas.height - v.y))
                    : CGRect(x: v.x, y: 0, width: max(0, canvas.width - v.x), height: canvas.height)
                var inner = ctx
                inner.clip(to: Path(keep))
                inner.draw(img, in: r)
                // the divider
                let line = horizontal
                    ? Path(CGRect(x: 0, y: v.y - 0.75, width: canvas.width, height: 1.5))
                    : Path(CGRect(x: v.x - 0.75, y: 0, width: 1.5, height: canvas.height))
                ctx.fill(line, with: .color(Theme.astroOnPlate))
            } else {
                ctx.draw(img, in: r)
            }
        }
    }
}

/// The simulated outlines in image px, drawn in the stage's view coordinates (crisp at any zoom).
struct SimOutlineLayer: View {
    let outlines: SimOutlines
    let xform: StageXform
    var layers: Set<String> = ["limb", "terminator", "grid", "lon0", "rings", "moons"]
    var labels = false
    static let lon0Ink = Theme.runOnPlate   // was red: red is for errors (ux-audit-2)

    var body: some View {
        Canvas { ctx, _ in
            func stroke(_ lines: [[[Double]]], _ color: Color, _ width: CGFloat, closed: Bool = false, dash: [CGFloat] = []) {
                for line in lines where line.count > 1 {
                    var p = Path()
                    for (i, q) in line.enumerated() where q.count >= 2 {
                        let v = xform.toView(q[0], q[1])
                        i == 0 ? p.move(to: v) : p.addLine(to: v)
                    }
                    if closed { p.closeSubpath() }
                    ctx.stroke(p, with: .color(color), style: StrokeStyle(lineWidth: width, dash: dash))
                }
            }
            if layers.contains("grid") { stroke(outlines.graticule, Theme.ink.opacity(0.28), 0.7) }
            if layers.contains("terminator") { stroke(outlines.terminator, Theme.astroOnPlate.opacity(0.9), 1.2, dash: [4, 3]) }
            if layers.contains("cm") { stroke(outlines.cm, Theme.astroOnPlate, 1.2) }
            if layers.contains("lon0"), let l = outlines.lon0 { stroke(l, Self.lon0Ink, 1.6) }
            if layers.contains("rings") {
                stroke(outlines.ringEdges, Theme.ink.opacity(0.7), 1)
                stroke(outlines.ringShadow, Theme.ink.opacity(0.45), 1, dash: [3, 3])
            }
            if layers.contains("limb") { stroke(outlines.limb, Theme.ink.opacity(0.9), 1.2, closed: true) }
            guard layers.contains("moons") else { return }
            for (marks, color, isShadow) in [(outlines.moons, Theme.ink, false), (outlines.shadows, Theme.astroOnPlate, true)] {
                for m in marks {
                    let c = xform.toView(m.x, m.y)
                    let r = max(3, m.r * xform.scale + 2)
                    ctx.stroke(Path(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r)),
                               with: .color(color), lineWidth: 1)
                    if labels {
                        let t = Text(isShadow ? "\(m.name) shadow" : m.name).font(.system(size: 11, weight: .medium)).foregroundStyle(color)
                        // moon names above, shadow names below, so a transit's pair never overlaps
                        ctx.draw(t, at: CGPoint(x: c.x, y: isShadow ? c.y + r + 8 : c.y - r - 8))
                    }
                }
            }
        }
    }
}
