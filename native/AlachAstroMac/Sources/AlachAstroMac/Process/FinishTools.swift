import AppKit
import SwiftUI

// Process → Finish (docs/design/finish.md): tone and curve, texture and clarity, colours, frame.
// Its steps are ordinary recipe steps; this file holds what is more than a row of sliders.

/// `POST /api/process/frame`: the crop's corners on the source image and the written size.
struct FrameInfo: Decodable, Sendable {
    let enabled: Bool; let outline: [[Double]]; let width: Int; let height: Int
    let oriented: Bool   // the image is measured: north / axis up can work
}

/// First section of the Finish tab: before / after and the saved presets.
struct FinishHeader: View {
    @Environment(ProcessStore.self) private var store
    @State private var naming = false
    @State private var name = ""

    var body: some View {
        @Bindable var store = store
        Section {
            Toggle("Show before Finish", isOn: $store.beforeFinish)
                .keyboardShortcut("\\", modifiers: [])
                .disabled(store.path == nil || !store.finishOn)
                .hint("Before / after  \\", "The picture as it was before this tab's tone, detail and colours.")
            HStack {
                Text("Preset")
                Spacer()
                Menu {
                    ForEach(store.finishPresets, id: \.self) { p in Button(p) { Task { await store.finishPreset("load", p) } } }
                    if store.finishPresets.isEmpty { Text("None saved yet") }
                    Divider()
                    Button("Save as preset…") { name = ""; naming = true }.disabled(!store.finishOn)
                    if !store.finishPresets.isEmpty {
                        Menu("Delete") {
                            ForEach(store.finishPresets, id: \.self) { p in Button(p) { Task { await store.finishPreset("remove", p) } } }
                        }
                    }
                } label: { Text(store.finishPresetName ?? "Choose") }
                .fixedSize()
            }
            .hint("Finish presets", "Only this tab's settings, to give any picture the same look. Apply to folder then uses them for a whole series.")
        } footer: {
            Text("Set by hand, after everything else. Auto never changes it.").font(.caption).foregroundStyle(.secondary)
        }
        .alert("Save finish preset", isPresented: $naming) {
            TextField("Name", text: $name)
            Button("Save") { Task { await store.finishPreset("save", name) } }
                .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
            Button("Cancel", role: .cancel) {}
        } message: { Text("Tone, detail, colours and frame as they are now.") }
    }
}

/// The colour ranges one at a time: pick a colour, then its hue, saturation and brightness.
struct ColourMixer: View {
    @Environment(ProcessStore.self) private var store
    let step: ProcStep
    @State private var pick = 0
    private static let names = ["Orange-red", "Yellow", "Green", "Blue"]
    private static let inks: [Color] = [Color(hex: 0xE2744A), Color(hex: 0xD9B84A), Color(hex: 0x5DA86B), Color(hex: 0x5B8FD6)]

    private func used(_ i: Int) -> Bool {
        ["hue", "saturation", "brightness"].contains { store.value(ProcKey(step: step.key, field: $0, index: i, part: 0)) != 0 }
    }

    var body: some View {
        HStack(spacing: 12) {
            ForEach(0..<4, id: \.self) { i in
                Button { pick = i } label: {
                    Circle().fill(Self.inks[i]).frame(width: 20, height: 20)
                        .overlay(Circle().strokeBorder(Theme.ink, lineWidth: pick == i ? 2 : 0).padding(-3))
                        .overlay(alignment: .bottom) { if used(i) { Circle().fill(Theme.ink).frame(width: 4, height: 4).offset(y: 9) } }
                        .frame(width: 30, height: 30).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Self.names[i])
                .accessibilityAddTraits(pick == i ? .isSelected : [])
                .hint(Self.names[i] + (used(i) ? " (changed)" : ""))
            }
            Spacer()
            Text(Self.names[pick]).font(.callout).foregroundStyle(.secondary)
        }
        ForEach(rows(step).filter { $0.key.index == pick }, id: \.id) { r in
            ProcSlider(key: r.key, label: r.key.field.capitalized, control: r.control)
        }
    }
}

/// Monotone cubic through the points, the same as the service's (PCHIP), for drawing.
func pchip(_ xs: [Double], _ ys: [Double], at v: Double) -> Double {
    let n = xs.count
    guard n > 1, ys.count == n else { return v }
    if v <= xs[0] { return ys[0] }
    if v >= xs[n - 1] { return ys[n - 1] }
    let h = (0..<(n - 1)).map { max(xs[$0 + 1] - xs[$0], 1e-9) }
    let d = (0..<(n - 1)).map { (ys[$0 + 1] - ys[$0]) / h[$0] }
    func end(_ h0: Double, _ h1: Double, _ d0: Double, _ d1: Double) -> Double {
        let s = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        if s * d0 <= 0 { return 0 }
        return d0 * d1 <= 0 && abs(s) > 3 * abs(d0) ? 3 * d0 : s
    }
    var m = [Double](repeating: d[0], count: n)
    if n > 2 {
        for i in 1..<(n - 1) {
            let w1 = 2 * h[i] + h[i - 1], w2 = h[i] + 2 * h[i - 1]
            m[i] = d[i - 1] * d[i] <= 0 ? 0 : (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
        }
        m[0] = end(h[0], h[1], d[0], d[1])
        m[n - 1] = end(h[n - 2], h[n - 3], d[n - 2], d[n - 3])
    }
    let k = xs.lastIndex { $0 <= v }.map { min($0, n - 2) } ?? 0
    let t = (v - xs[k]) / h[k], t2 = t * t, t3 = t2 * t
    return (2 * t3 - 3 * t2 + 1) * ys[k] + (t3 - 2 * t2 + t) * h[k] * m[k] + (3 * t2 - 2 * t3) * ys[k + 1] + (t3 - t2) * h[k] * m[k + 1]
}

/// The tone curve: five points over the histogram of the picture before Finish. The first moves
/// sideways only (black stays black); a point never passes its neighbours.
struct CurveEditor: View {
    @Environment(ProcessStore.self) private var store
    @State private var active: Int?
    private static let names = ["Black", "Shadows", "Middle", "Highlights", "White"]

    var body: some View {
        let c = store.curve
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Curve").font(.callout)
                Spacer()
                Button("Straight") { store.straightCurve() }
                    .buttonStyle(.plain).font(.callout).foregroundStyle(Theme.muted)
                    .disabled(store.curveIsStraight)
            }
            GeometryReader { g in
                let size = g.size
                let at = { (i: Int) in CGPoint(x: c.x[i] * size.width, y: (1 - c.y[i]) * size.height) }
                ZStack {
                    Canvas { ctx, s in draw(ctx, s, c) }
                    ForEach(c.x.indices, id: \.self) { i in
                        Circle().fill(active == i ? Theme.astro : Theme.ink)
                            .frame(width: 11, height: 11)
                            .position(at(i))
                            .accessibilityElement()
                            .accessibilityLabel("\(Self.names[min(i, 4)]) point")
                            .accessibilityValue(String(format: "%.0f to %.0f %%", c.x[i] * 100, c.y[i] * 100))
                            .accessibilityAdjustableAction { dir in
                                store.moveCurvePoint(i, x: c.x[i], y: c.y[i] + (dir == .increment ? 0.02 : -0.02), dragging: false)
                            }
                    }
                }
                .contentShape(Rectangle())
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { e in
                            if active == nil {   // the nearest point, when it is near
                                let near = c.x.indices.min { hypot(at($0).x - e.startLocation.x, at($0).y - e.startLocation.y)
                                                              < hypot(at($1).x - e.startLocation.x, at($1).y - e.startLocation.y) }
                                guard let i = near, hypot(at(i).x - e.startLocation.x, at(i).y - e.startLocation.y) < 24 else { return }
                                active = i
                            }
                            guard let i = active, size.width > 0, e.translation != .zero else { return }
                            store.moveCurvePoint(i, x: e.location.x / size.width, y: 1 - e.location.y / size.height, dragging: true)
                        }
                        .onEnded { e in
                            if let i = active, e.translation != .zero, size.width > 0 {
                                store.moveCurvePoint(i, x: e.location.x / size.width, y: 1 - e.location.y / size.height, dragging: false)
                            }
                            active = nil
                        }
                )
            }
            .aspectRatio(1.35, contentMode: .fit)
            .padding(6)
            .background(Theme.plate, in: RoundedRectangle(cornerRadius: 8))
        }
        .hint("Tone curve", "Drag a point up to brighten its tones, down to darken them. Left is dark, right is bright; behind it, the picture's histogram before Finish.")
        .task(id: store.path) { await store.loadHistogram() }
    }

    private func draw(_ ctx: GraphicsContext, _ s: CGSize, _ c: (x: [Double], y: [Double])) {
        for k in 1..<4 {
            var p = Path()
            let f = CGFloat(k) / 4
            p.move(to: CGPoint(x: s.width * f, y: 0)); p.addLine(to: CGPoint(x: s.width * f, y: s.height))
            p.move(to: CGPoint(x: 0, y: s.height * f)); p.addLine(to: CGPoint(x: s.width, y: s.height * f))
            ctx.stroke(p, with: .color(Theme.ink.opacity(0.10)), lineWidth: 1)
        }
        if let h = store.histogramBefore?.l, h.count > 2 {
            let peak = sqrt(Double(h.dropFirst(2).dropLast().max() ?? 1))
            var p = Path()
            p.move(to: CGPoint(x: 0, y: s.height))
            for (k, n) in h.enumerated() {
                p.addLine(to: CGPoint(x: s.width * CGFloat(k) / CGFloat(h.count - 1),
                                      y: s.height * (1 - min(1, CGFloat(sqrt(Double(n)) / max(peak, 1))) * 0.9)))
            }
            p.addLine(to: CGPoint(x: s.width, y: s.height))
            ctx.fill(p, with: .color(Theme.ink.opacity(0.14)))
        }
        var line = Path()
        for k in 0...120 {
            let v = Double(k) / 120
            let q = CGPoint(x: v * s.width, y: (1 - min(max(pchip(c.x, c.y, at: v), 0), 1)) * s.height)
            k == 0 ? line.move(to: q) : line.addLine(to: q)
        }
        ctx.stroke(line, with: .color(Theme.ink), lineWidth: 1.6)
    }
}

/// Under the frame's sliders: see it cropped, and what will be written.
struct FrameFooter: View {
    @Environment(ProcessStore.self) private var store
    var body: some View {
        @Bindable var store = store
        Toggle("Show framed", isOn: $store.showFramed)
            .hint("Show framed", "The picture as Save and Export… will write it, with crop, turn, size and output sharpening. Off: the whole picture with the crop's outline.")
        if let f = store.frameInfo, f.enabled {
            LabeledContent("Written size", value: "\(f.width) × \(f.height) px").font(.callout)
            if !f.oriented, store.choice("frame", "orient") != "as_is" {
                Text("This image is not measured, so its north is unknown: nothing is turned. Measure it first.")
                    .font(.caption).foregroundStyle(Theme.run)
            }
        }
    }
}

/// The crop on the stage: outside dimmed, a line around it and a tick at its top edge.
struct FrameOutline: View {
    let info: FrameInfo
    let camera: StageCamera

    var body: some View {
        Canvas { ctx, size in
            let pts = info.outline.filter { $0.count == 2 }.map { camera.toView($0[0], $0[1]) }
            guard pts.count == 4 else { return }
            var box = Path()
            box.addLines(pts)
            box.closeSubpath()
            var outside = Path(CGRect(origin: .zero, size: size))
            outside.addPath(box)
            ctx.fill(outside, with: .color(.black.opacity(0.55)), style: FillStyle(eoFill: true))
            ctx.stroke(box, with: .color(Theme.astroOnPlate), lineWidth: 1.5)
            // which side will be up
            let top = CGPoint(x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2)
            let mid = CGPoint(x: (pts[0].x + pts[2].x) / 2, y: (pts[0].y + pts[2].y) / 2)
            let d = max(hypot(top.x - mid.x, top.y - mid.y), 1)
            var tick = Path()
            tick.move(to: top)
            tick.addLine(to: CGPoint(x: top.x + (mid.x - top.x) / d * 14, y: top.y + (mid.y - top.y) / d * 14))
            ctx.stroke(tick, with: .color(Theme.astroOnPlate), lineWidth: 2.5)
        }
        .accessibilityHidden(true)
    }
}
