import SwiftUI

/// The image with its outline frame drawn on top, plus floating Liquid Glass controls.
struct FrameStage: View {
    @Environment(SessionStore.self) private var store
    @State private var zoom: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea(.container, edges: .top)
            if let img = store.image, let d = store.detail {
                GeometryReader { geo in
                    let t = transform(for: d, in: geo.size)
                    let w = CGFloat(d.width) * t.scale, h = CGFloat(d.height) * t.scale
                    ZStack {
                        Image(nsImage: img)
                            .interpolation(zoom * pinch * t.scale > 2 ? .none : .high)
                            .resizable()
                            .frame(width: w, height: h)
                            .position(x: t.dx + w / 2, y: t.dy + h / 2)
                        if store.showOutline, let o = d.overlay {
                            OverlayCanvas(overlay: o, t: t, moons: store.showMoons)
                        }
                    }
                    .frame(width: geo.size.width, height: geo.size.height)
                    .scaleEffect(zoom * pinch)
                    .clipped()
                    .gesture(MagnifyGesture().updating($pinch) { v, s, _ in s = v.magnification }
                        .onEnded { zoom = max(0.5, min(zoom * $0.magnification, 12)) })
                    .onTapGesture(count: 2) { withAnimation(.smooth) { zoom = 1 } }
                }
                .animation(.smooth(duration: 0.35), value: store.fitPlanet)
            } else if store.loading || store.selection != nil {
                ProgressView()
            }
        }
        .overlay(alignment: .bottom) {
            if let m = store.detail?.measurement { HUD(m: m) }
        }
        .overlay(alignment: .topTrailing) { ZoomControls(zoom: $zoom).padding(14) }
    }

    /// Image px -> view points. Fits the planet (and Saturn's rings) or the whole frame.
    private func transform(for d: FrameDetail, in size: CGSize) -> ViewTransform {
        var rect = CGRect(x: -0.5, y: -0.5, width: Double(d.width), height: Double(d.height))
        if store.fitPlanet, let m = d.measurement {
            let r = m.eqRadiusPx * (m.target == "saturn" ? 2.6 : 1.35)
            rect = CGRect(x: m.centerX - r, y: m.centerY - r, width: 2 * r, height: 2 * r)
        }
        let s = min(size.width / rect.width, size.height / rect.height) * 0.92
        return ViewTransform(
            scale: s,
            dx: size.width / 2 - (rect.midX + 0.5) * s,
            dy: size.height / 2 - (rect.midY + 0.5) * s)
    }
}

struct ViewTransform {
    let scale: CGFloat, dx: CGFloat, dy: CGFloat
    /// Pixel centres sit at +0.5 (origin at the centre of the top-left pixel).
    func point(_ p: [Double]) -> CGPoint {
        CGPoint(x: (p[0] + 0.5) * scale + dx, y: (p[1] + 0.5) * scale + dy)
    }
}

struct OverlayCanvas: View {
    let overlay: Overlay
    let t: ViewTransform
    let moons: Bool

    var body: some View {
        Canvas { ctx, _ in
            func line(_ pts: [[Double]], closed: Bool) -> Path {
                var p = Path()
                p.addLines(pts.map(t.point))
                if closed { p.closeSubpath() }
                return p
            }
            ctx.stroke(line(overlay.limb, closed: true), with: .color(.astro), lineWidth: 1.4)
            let guide = StrokeStyle(lineWidth: 1, dash: [4, 3])
            ctx.stroke(line(overlay.equator, closed: false), with: .color(.astro.opacity(0.75)), style: guide)
            ctx.stroke(line(overlay.meridian, closed: false), with: .color(.astro.opacity(0.75)), style: guide)
            for r in overlay.rings {
                ctx.stroke(line(r.points, closed: false), with: .color(.run.opacity(0.85)), lineWidth: 1)
            }
            if moons {
                for m in overlay.moons {
                    let c = t.point([m.x, m.y])
                    ctx.stroke(Path(ellipseIn: CGRect(x: c.x - 7, y: c.y - 7, width: 14, height: 14)),
                               with: .color(.run), lineWidth: 1.2)
                    ctx.draw(Text(m.name).font(.caption2.weight(.medium)).foregroundStyle(Color.run),
                             at: CGPoint(x: c.x, y: c.y - 15))
                }
            }
        }
        .allowsHitTesting(false)
    }
}

/// Floating measurement summary in Liquid Glass capsules, merged by a GlassEffectContainer.
struct HUD: View {
    let m: MeasurementInfo

    var body: some View {
        GlassEffectContainer(spacing: 10) {
            HStack(spacing: 10) {
                chip("scope", String(format: "%.2f, %.2f px", m.centerX, m.centerY))
                chip("circle", String(format: "R %.2f px", m.eqRadiusPx))
                chip("location.north.line", String(format: "N %+.1f°%@", m.rotationDeg, m.mirrored ? " · mirrored" : ""))
                if let q = m.quality {
                    chip(m.needsReview ? "exclamationmark.triangle" : "checkmark.seal",
                         String(format: "Q %.2f", q), tint: m.needsReview ? .run : .astro)
                }
            }
        }
        .padding(.bottom, 18)
    }

    private func chip(_ symbol: String, _ text: String, tint: Color? = nil) -> some View {
        Label(text, systemImage: symbol)
            .font(.callout.monospacedDigit())
            .padding(.horizontal, 14).padding(.vertical, 8)
            .glassEffect(tint.map { .regular.tint($0.opacity(0.35)) } ?? .regular, in: .capsule)
    }
}

struct ZoomControls: View {
    @Binding var zoom: CGFloat
    @Environment(SessionStore.self) private var store

    var body: some View {
        GlassEffectContainer(spacing: 6) {
            VStack(spacing: 6) {
                Button { withAnimation(.smooth) { zoom = min(zoom * 1.5, 12) } } label: {
                    Image(systemName: "plus.magnifyingglass").frame(width: 30, height: 30)
                }
                Button { withAnimation(.smooth) { zoom = max(zoom / 1.5, 0.5) } } label: {
                    Image(systemName: "minus.magnifyingglass").frame(width: 30, height: 30)
                }
                Button { withAnimation(.smooth) { zoom = 1 } } label: {
                    Image(systemName: "1.magnifyingglass").frame(width: 30, height: 30)
                }
            }
            .buttonStyle(.glass)
        }
    }
}

struct MeasurementInspector: View {
    @Environment(SessionStore.self) private var store

    var body: some View {
        Form {
            if let d = store.detail {
                Section("Frame") {
                    LabeledContent("Size", value: "\(d.width) × \(d.height)")
                    LabeledContent("Data", value: d.dtype)
                }
                if let m = d.measurement {
                    Section("Measurement") {
                        LabeledContent("Target", value: m.target.capitalized)
                        LabeledContent("Time", value: String(m.time.suffix(8)) + " UT")
                        LabeledContent("Time source", value: m.timeSource)
                        LabeledContent("Method", value: m.method)
                        LabeledContent("Centre x", value: String(format: "%.2f px", m.centerX))
                        LabeledContent("Centre y", value: String(format: "%.2f px", m.centerY))
                        LabeledContent("Radius", value: String(format: "%.2f px", m.eqRadiusPx))
                        LabeledContent("North", value: String(format: "%+.2f°", m.rotationDeg))
                        LabeledContent("Mirrored", value: m.mirrored ? "Yes" : "No")
                    }
                    if let e = m.ephemeris {
                        Section("Ephemeris") {
                            ForEach((e.cm ?? [:]).sorted(by: { $0.key < $1.key }), id: \.key) { k, v in
                                LabeledContent("CM \(k)", value: String(format: "%.2f°", v))
                            }
                            if let de = e.de { LabeledContent("De", value: String(format: "%+.2f°", de)) }
                            if let ds = e.ds { LabeledContent("Ds", value: String(format: "%+.2f°", ds)) }
                            if let dia = e.eqDiameterArcsec {
                                LabeledContent("Diameter", value: String(format: "%.2f″", dia))
                            }
                        }
                    }
                } else {
                    Text("Not measured").foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
    }
}
