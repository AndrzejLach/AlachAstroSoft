import SwiftUI

// MARK: - the moons across the night (Ephemeris E4, docs/design/ephemeris-visual.md §3.1 item 4; GET /api/ephem/strip)
//
// The moons' east-west offsets against time, the planet (and Saturn's rings) a band in the middle.

struct StripMoonDTO: Decodable, Sendable {
    let name: String
    let x: [Double]
    let y: [Double]
    let east: [Double]
    let north: [Double]
    let behind: [Double]
    let hidden: [Double]
}

struct StripDTO: Decodable, Sendable {
    let planet: String
    let night: String?
    let times: [String]
    let stepMin: Double
    let ringOuterRadii: Double?
    let polarRatio: Double
    let moons: [StripMoonDTO]
}

extension EphemerisStore {
    var hasStrip: Bool { ["jupiter", "saturn"].contains(planet) }

    func loadStrip() async {
        guard hasStrip, plan?.needsSite == false else { strip = nil; return }
        let key = "\(planet)|\(nightString)|\(plannerSite)"
        guard key != stripKey else { return }
        stripKey = key
        do {
            let s: StripDTO = try await service.getJSON("api/ephem/strip",
                                                       ["planet": planet, "date": nightString, "site": plannerSite, "step": "5m"])
            guard stripKey == key else { return }
            strip = s
        } catch {
            guard stripKey == key else { return }
            stripKey = ""
            strip = nil
        }
    }
}

/// The moons across the night on the timeline's axis: time to the right, east (as on the disc, left)
/// at the top. Under the disc instead of the altitude (Altitude | Moons).
struct MoonsTimeline: View {
    @Environment(EphemerisStore.self) private var store
    let data: StripDTO

    var body: some View {
        let times = data.times.compactMap(PlannerTime.date)
        GeometryReader { geo in
            Canvas { ctx, size in draw(ctx, size, times) }
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 0).onChanged { g in
                    guard let r = store.nightRange else { return }
                    let f = min(max(g.location.x / geo.size.width, 0), 1)
                    store.cursor = r.lowerBound.addingTimeInterval(r.upperBound.timeIntervalSince(r.lowerBound) * f)
                    store.scheduleMoment()
                })
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Moons across the night, east at the top")
        .accessibilityAdjustableAction { dir in store.moveCursor(minutes: dir == .increment ? 15 : -15) }
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize, _ times: [Date]) {
        guard let r = store.nightRange, times.count > 1 else { return }
        let sky = store.orientation == "sky"
        func off(_ m: StripMoonDTO) -> [Double] { sky ? m.east : m.x }
        let half = max(6, (data.moons.filter { !["Hyperion", "Iapetus"].contains($0.name) }.flatMap(off).map(abs).max() ?? 10) * 1.06)
        let w = size.width, h = size.height - 28, mid = h / 2
        func px(_ t: Date) -> CGFloat { CGFloat(t.timeIntervalSince(r.lowerBound) / r.upperBound.timeIntervalSince(r.lowerBound)) * w }
        func py(_ x: Double) -> CGFloat { mid - CGFloat(max(-half, min(half, x)) / half) * mid }   // east (+x) up
        let pts = store.plannerPoints
        for i in pts.indices.dropLast() {
            let c = NightTimeline.sky.opacity(NightTimeline.skyOpacity((pts[i].sunAlt + pts[i + 1].sunAlt) / 2))
            ctx.fill(Path(CGRect(x: px(pts[i].t), y: 0, width: px(pts[i + 1].t) - px(pts[i].t), height: h)), with: .color(c))
        }
        if let ring = data.ringOuterRadii {
            ctx.fill(Path(CGRect(x: 0, y: py(ring), width: w, height: py(-ring) - py(ring))), with: .color(Theme.ink.opacity(0.07)))
        }
        ctx.fill(Path(CGRect(x: 0, y: py(1), width: w, height: py(-1) - py(1))), with: .color(Theme.ink.opacity(0.2)))
        for t in NightTimeline.ticks(r) {
            ctx.stroke(Path { $0.move(to: .init(x: px(t), y: 0)); $0.addLine(to: .init(x: px(t), y: h + 4)) }, with: .color(Theme.line.opacity(0.6)), lineWidth: 0.5)
            ctx.draw(Text(PlannerTime.utHM.string(from: t)).font(.caption2.monospacedDigit()).foregroundStyle(Theme.ink), at: .init(x: px(t), y: h + 10))
            ctx.draw(Text(PlannerTime.localHM.string(from: t)).font(.caption2.monospacedDigit()).foregroundStyle(Theme.muted), at: .init(x: px(t), y: h + 22))
        }
        for m in data.moons where off(m).contains(where: { abs($0) <= half }) {
            let xs = off(m), col = EventTint.moon(m.name)
            var seen = Path(), hidden = Path(), last: Bool?
            for i in times.indices where i < xs.count {
                let p = CGPoint(x: px(times[i]), y: py(xs[i])), hid = i < m.hidden.count && m.hidden[i] > 0.5
                if last == nil { if hid { hidden.move(to: p) } else { seen.move(to: p) } }
                else if last == hid { if hid { hidden.addLine(to: p) } else { seen.addLine(to: p) } }
                else if hid { seen.addLine(to: p); hidden.move(to: p) } else { hidden.addLine(to: p); seen.move(to: p) }
                last = hid
            }
            ctx.stroke(seen, with: .color(col), lineWidth: 1.6)
            ctx.stroke(hidden, with: .color(col.opacity(0.5)), style: StrokeStyle(lineWidth: 1, dash: [1.5, 3]))
        }
        drawNames(ctx, CGSize(width: w, height: h), data.moons.map { m in
            let xs = off(m)
            return (m, times.indices.filter { $0 < xs.count }.map { CGPoint(x: px(times[$0]), y: py(xs[$0])) }, xs.allSatisfy { abs($0) > half })
        })
        ctx.draw(Text("E").font(.caption2.weight(.semibold)).foregroundStyle(Theme.muted), at: .init(x: w - 6, y: 8))
        ctx.draw(Text("W").font(.caption2.weight(.semibold)).foregroundStyle(Theme.muted), at: .init(x: w - 6, y: h - 8))
        let c = px(store.cursor)
        ctx.stroke(Path { $0.move(to: .init(x: c, y: 0)); $0.addLine(to: .init(x: c, y: h)) }, with: .color(Theme.astro), lineWidth: 1.5)
    }
    /// Every moon's name on its own line, at the first place where no other line or name is in the way
    /// (else the freest one). A moon beyond the chart all night has no line, only its name at that edge.
    private func drawNames(_ ctx: GraphicsContext, _ size: CGSize, _ moons: [(StripMoonDTO, [CGPoint], Bool)]) {
        var taken = [CGRect(x: size.width - 14, y: 0, width: 14, height: 16), CGRect(x: size.width - 14, y: size.height - 16, width: 14, height: 16)]
        func text(_ s: String, _ m: StripMoonDTO) -> GraphicsContext.ResolvedText {
            ctx.resolve(Text(s).font(.system(size: 9, weight: .medium)).foregroundStyle(EventTint.moon(m.name)))
        }
        var x = CGFloat(6)
        for (m, pts, out) in moons where out {
            guard let p = pts.first else { continue }
            let east = p.y < size.height / 2, t = text("\(m.name) (farther \(east ? "east" : "west"))", m), s = t.measure(in: size)
            let box = CGRect(x: x, y: east ? 2 : size.height - s.height - 2, width: s.width, height: s.height)
            ctx.draw(t, in: box)
            taken.append(box)
            x += s.width + 12
        }
        for (m, pts, out) in moons where !out {
            let t = text(m.name, m), s = t.measure(in: size)
            var best: (CGFloat, CGRect)?
            search: for i in stride(from: 0, to: pts.count, by: 3) where pts[i].x + 6 + s.width < size.width {
                guard i >= m.hidden.count || m.hidden[i] <= 0.5 else { continue }
                for up in [true, false] {
                    let box = CGRect(x: pts[i].x + 6, y: pts[i].y + (up ? -s.height - 2 : 2), width: s.width, height: s.height)
                    guard box.minY >= 0, box.maxY <= size.height, !taken.contains(where: { $0.insetBy(dx: -4, dy: -1).intersects(box) }) else { continue }
                    var free = CGFloat.infinity   // from the box's middle to the nearest line, its own included
                    for (_, q, o) in moons where !o {
                        for c in q where c.x >= box.minX && c.x <= box.maxX { free = min(free, abs(c.y - box.midY)) }
                    }
                    if free > (best?.0 ?? -1) + 0.5 { best = (free, box) }
                    if free >= s.height / 2 + 0.5 { break search }
                }
            }
            if let (_, box) = best { ctx.draw(t, in: box); taken.append(box) }
        }
    }
}
