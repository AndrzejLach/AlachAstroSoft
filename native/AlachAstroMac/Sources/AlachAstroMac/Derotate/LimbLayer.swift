import AppKit
import Charts
import SwiftUI

struct LimbLayer: View {
    let points: [[Double]]
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        let pts = points
        Canvas { ctx, _ in
            var p = Path()
            p.addLines(pts.map { t.toView($0[0], $0[1]) })
            p.closeSubpath()
            ctx.stroke(p, with: .color(Theme.astroOnPlate), lineWidth: 1.2)
        }
    }
}
