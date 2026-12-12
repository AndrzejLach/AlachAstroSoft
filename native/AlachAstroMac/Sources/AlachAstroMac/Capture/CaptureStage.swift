import AppKit
import SwiftUI

/// The live preview and the target over it: the only part of the stage redrawn per preview frame.
struct CaptureStage: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let live = store.live
        ImageStage(image: live.image, pixelSize: store.pixelSize, camera: store.stage) { cam in
            if store.isRunning {
                TargetOverlay(target: live.frame.target, size: store.pixelSize, expected: store.expectedDiscPx, camera: cam)
            }
        }
    }
}

/// Recording progress over the stage, while a recording runs.
struct LiveRecordingHUD: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        if let r = store.live.recording, !r.finished { RecordingHUD(r: r).padding(.bottom, 16) }
    }
}

/// Histogram and seeing trace under the stage.
struct CaptureMeters: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let live = store.live
        HStack(alignment: .top, spacing: 20) {
            HistogramView(hist: live.frame.histogram, peakPct: live.frame.peakPct, saturatedPct: live.frame.saturatedPct)
            SeeingTrace(points: live.seeing, now: CaptureStore.seeingNow(live.seeing))
        }
    }
}

/// The sidebar's "Now" rows (counters at 5 Hz).
struct CaptureNowRows: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let s = store.live.counters
        LabeledContent("Frames") { Text("\(s.frames)").monospacedDigit() }
        LabeledContent("Rate") { Text(String(format: "%.1f fps", s.fps)).monospacedDigit() }
        LabeledContent("Dropped") { Text("\(s.dropped)").monospacedDigit() }
        if s.restarts > 0 { LabeledContent("Video restarts") { Text("\(s.restarts)").monospacedDigit() } }
        if let t = s.temperature { LabeledContent("Sensor") { Text(String(format: "%.1f °C", t)).monospacedDigit() } }
        if store.uses("collimate") { Label("Also feeding Collimate", systemImage: "scope").font(.caption) }
        if store.live.roiMoves > 0 { LabeledContent("ROI moves") { Text("\(store.live.roiMoves)").monospacedDigit() } }
    }
}

/// fps, frame count and dropped frames over the stage.
struct RateHUD: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        let s = store.live.counters
        VStack(alignment: .leading, spacing: 2) {
            Text(String(format: "%.0f fps", s.fps)).font(Theme.brand(24, .semibold).monospacedDigit())
            HStack(spacing: 8) {
                Text("\(s.width) × \(s.height)")
                Text(s.raw16 ? "RAW16" : "RAW8")
                if let t = s.temperature { Text(String(format: "%.1f °C", t)) }
            }
            .font(.caption.monospacedDigit())
            if s.dropped > 0 || s.timeouts > 0 {
                Text("dropped \(s.dropped) · timeouts \(s.timeouts)").font(.caption.monospacedDigit()).foregroundStyle(Theme.run)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .glassEffect(.regular, in: .rect(cornerRadius: 14))
        .help("Frames per second arriving from the camera, the ROI and bit depth; dropped = frames the camera's own buffer lost")
    }
}

/// Recording progress over the stage.
struct RecordingHUD: View {
    let r: RecordingStats

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "record.circle.fill").foregroundStyle(.red).symbolEffect(.pulse)
            VStack(alignment: .leading, spacing: 2) {
                Text("\(r.frames) frames · \(String(format: "%.1f s", r.seconds))").font(.callout.monospacedDigit().weight(.semibold))
                Text(String(format: "%.0f MB/s", r.mbPerSecond) + (r.dropped > 0 ? " · \(r.dropped) dropped" : ""))
                    .font(.caption.monospacedDigit()).foregroundStyle(r.dropped > 0 ? Theme.run : .secondary)
            }
            if let p = r.progress { ProgressView(value: p).frame(width: 140) }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .glassEffect(.regular.tint(.red.opacity(0.15)), in: .capsule)
    }
}

/// Crosshair at the frame centre and the detected target (its equivalent-area circle).
struct TargetOverlay: View {
    let target: FrameTarget?
    let size: CGSize
    var expected: Double?     // expected equatorial diameter, px
    let camera: StageCamera

    var body: some View {
        let t = camera.xform
        Canvas { ctx, _ in
            let c = t.toView(Double(size.width) / 2 - 0.5, Double(size.height) / 2 - 0.5)
            var cross = Path()
            cross.move(to: CGPoint(x: c.x - 12, y: c.y)); cross.addLine(to: CGPoint(x: c.x + 12, y: c.y))
            cross.move(to: CGPoint(x: c.x, y: c.y - 12)); cross.addLine(to: CGPoint(x: c.x, y: c.y + 12))
            ctx.stroke(cross, with: .color(Theme.astroOnPlate.opacity(0.6)), lineWidth: 1)
            if let g = target {
                let p0 = t.toView(g.x - g.radius, g.y - g.radius), p1 = t.toView(g.x + g.radius, g.y + g.radius)
                ctx.stroke(Path(ellipseIn: CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y)),
                           with: .color(Theme.astroOnPlate.opacity(0.5)), style: StrokeStyle(lineWidth: 1, dash: [5, 4]))
            }
            if let d = expected, d > 4 {   // the globe the equipment setup predicts, on the target (or the centre)
                let cx = target?.x ?? Double(size.width) / 2 - 0.5, cy = target?.y ?? Double(size.height) / 2 - 0.5
                let p0 = t.toView(cx - d / 2, cy - d / 2), p1 = t.toView(cx + d / 2, cy + d / 2)
                ctx.stroke(Path(ellipseIn: CGRect(x: p0.x, y: p0.y, width: p1.x - p0.x, height: p1.y - p0.y)),
                           with: .color(Theme.runOnPlate.opacity(0.7)), style: StrokeStyle(lineWidth: 1, dash: [2, 4]))
            }
        }
        .allowsHitTesting(false)
    }
}
