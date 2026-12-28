import SwiftUI

// MARK: - the moon strip (Ephemeris E4, docs/design/ephemeris-visual.md §3.1 item 4; GET /api/ephem/strip)
//
// Time runs down, the moons' east-west offsets across, the planet (and Saturn's rings) a band in
// the middle. East is on the left, as on the disc (axis up and sky both keep east left).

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

struct MoonStrip: View {
    @Environment(EphemerisStore.self) private var store
    let data: StripDTO
    var height: CGFloat = 360

    /// The span shown: the dark part of the night (sunset to sunrise), else the whole night.
    private var span: (Date, Date)? {
        if let a = PlannerTime.date(store.plan?.sunset), let b = PlannerTime.date(store.plan?.sunrise), a < b { return (a, b) }
        guard let a = PlannerTime.date(data.times.first), let b = PlannerTime.date(data.times.last), a < b else { return nil }
        return (a, b)
    }

    /// Half-width in planet radii: Callisto for Jupiter, Titan for Saturn (farther moons are cut at the edge).
    private var half: Double {
        let far = data.moons.filter { !["Hyperion", "Iapetus"].contains($0.name) }
            .flatMap { offsets($0) }.map(abs).max() ?? 10
        return max(6, far * 1.06)
    }

    private func offsets(_ m: StripMoonDTO) -> [Double] { store.orientation == "sky" ? m.east : m.x }

    var body: some View {
        let times = data.times.compactMap(PlannerTime.date)
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                ForEach(data.moons.map(\.name), id: \.self) { n in
                    HStack(spacing: 3) {
                        Circle().fill(EventTint.moon(n)).frame(width: 6, height: 6)
                        Text(String(n.prefix(2))).font(.caption2)
                    }
                    .hint(n)
                }
            }
            .foregroundStyle(.secondary)
            GeometryReader { geo in
                Canvas { ctx, size in draw(ctx, size, times) }
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0).onChanged { g in
                        guard let (a, b) = span else { return }
                        let f = min(max(g.location.y / geo.size.height, 0), 1)
                        store.cursor = a.addingTimeInterval(b.timeIntervalSince(a) * f)
                        store.scheduleMoment()
                    })
            }
            .frame(height: height)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Moons over the night, east to the left, time downwards")
            HStack {
                Text("E").fontWeight(.semibold)
                Spacer()
                Text(store.orientation == "sky" ? "on the sky" : "along the equator").foregroundStyle(.secondary)
                Spacer()
                Text("W").fontWeight(.semibold)
            }
            .font(.caption2)
        }
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize, _ times: [Date]) {
        guard let (a, b) = span, times.count > 1 else { return }
        let total = b.timeIntervalSince(a)
        let w = size.width, h = size.height
        func px(_ x: Double) -> CGFloat { w / 2 - CGFloat(x / half) * (w / 2) }  // east (+x) to the left
        func py(_ t: Date) -> CGFloat { CGFloat(t.timeIntervalSince(a) / total) * h }
        // hour lines and labels
        var t = Date(timeIntervalSince1970: (a.timeIntervalSince1970 / 3600).rounded(.up) * 3600)
        while t < b {
            let y = py(t)
            ctx.stroke(Path { $0.move(to: .init(x: 0, y: y)); $0.addLine(to: .init(x: w, y: y)) },
                       with: .color(Theme.line.opacity(0.5)), lineWidth: 0.5)
            if Int(t.timeIntervalSince1970 / 3600) % 2 == 0 {
                ctx.draw(Text(PlannerTime.utHM.string(from: t)).font(.system(size: 9).monospacedDigit()).foregroundStyle(Theme.muted),
                         at: .init(x: 2, y: y - 6), anchor: .leading)
            }
            t.addTimeInterval(3600)
        }
        // rings, then the planet
        if let r = data.ringOuterRadii {
            ctx.fill(Path(CGRect(x: px(r), y: 0, width: px(-r) - px(r), height: h)), with: .color(Theme.ink.opacity(0.06)))
        }
        ctx.fill(Path(CGRect(x: px(1), y: 0, width: px(-1) - px(1), height: h)), with: .color(Theme.ink.opacity(0.18)))
        // the moons: solid in front or beside the planet, dotted behind the disc or in its shadow
        for m in data.moons {
            let xs = offsets(m)
            let col = EventTint.moon(m.name)
            var paths = [Path(), Path()]  // [seen, hidden]
            var last: Int?
            for i in times.indices where i < xs.count {
                guard times[i] >= a.addingTimeInterval(-300), times[i] <= b.addingTimeInterval(300) else { last = nil; continue }
                let p = CGPoint(x: px(max(-half, min(half, xs[i]))), y: py(times[i]))
                let k = i < m.hidden.count && m.hidden[i] > 0.5 ? 1 : 0
                if let l = last, l != k { paths[l].addLine(to: p); paths[k].move(to: p) }
                else if last == nil { paths[k].move(to: p) }
                else { paths[k].addLine(to: p) }
                last = k
            }
            ctx.stroke(paths[0], with: .color(col), lineWidth: 1.6)
            ctx.stroke(paths[1], with: .color(col.opacity(0.5)), style: StrokeStyle(lineWidth: 1, dash: [1.5, 3]))
        }
        // the cursor
        if store.cursor >= a && store.cursor <= b {
            let y = py(store.cursor)
            ctx.stroke(Path { $0.move(to: .init(x: 0, y: y)); $0.addLine(to: .init(x: w, y: y)) },
                       with: .color(Theme.astro), lineWidth: 1.5)
        }
    }
}
