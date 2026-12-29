import SwiftUI

// Facts for imagers at the moment (docs/design/ephemeris-from-web.md, P2 and P5): brightness and
// constellation, what the air does to the picture, the Moon, Mars' season, the inner planets'
// elongation and half phase, and the whole-sky map. All from GET /api/ephem/moment.

struct MoonNow: Decodable, Sendable { let lit: Double; let altDeg: Double?; let awayDeg: Double }
struct ElongationDTO: Decodable, Sendable { let deg: Double; let side: String }
struct MarsDTO: Decodable, Sendable { let lsDeg: Double; let season: String }

struct MomentFacts: Decodable, Sendable {
    let magnitude: Double?
    let constellation: String
    let elongation: ElongationDTO
    let moon: MoonNow
    let raDeg: Double          // J2000, for the stars behind the planet
    let decDeg: Double
    let refractionArcmin: Double?
    let dispersionArcsec: Double?
    let mars: MarsDTO?
    let dichotomy: String?
}

struct SkyBody: Decodable, Sendable, Hashable { let name: String; let alt: Double; let az: Double }
struct PlanSite: Decodable, Sendable { let lat: Double; let lon: Double }

extension EphemerisStore {
    /// "Cetus · magnitude 0.8 · 18.2″ · red–blue 0.9″ at its best" under the verdict.
    var factsLine: String? {
        guard let m = moment, m.planet == planet, let f = m.facts else { return nil }
        var parts = [f.constellation]
        if let mag = f.magnitude { parts.append(String(format: "magnitude %.1f", mag).replacingOccurrences(of: "-", with: "−")) }
        if let d = m.geometry["diam eq\""]?.double { parts.append(String(format: "%.1f″", d)) }
        if let r = bestDispersion { parts.append(String(format: "red–blue %.1f″ at its best", r)) }
        return parts.joined(separator: " · ")
    }

    /// Red-blue dispersion at the night's best moment (arcsec), without an ADC.
    var bestDispersion: Double? {
        guard let p = plan, let b = p.best, let d45 = p.dispersion45Arcsec, b.altDeg > 0 else { return nil }
        return d45 / tan(max(b.altDeg, 3) * .pi / 180)
    }

    /// The Moon spoils contrast when it is up, bright and near.
    static func moonIsNear(_ m: MoonNow) -> Bool { m.lit > 0.5 && m.awayDeg < 30 && (m.altDeg ?? 0) > 0 }
}

/// Rows of the inspector: the air, the Moon, and what is special about this planet now.
struct FactsSection: View {
    let facts: MomentFacts
    let planet: String
    let parallactic: Double?

    var body: some View {
        Section("Imaging") {
            if let d = facts.dispersionArcsec {
                row("Red–blue spread", String(format: "%.1f″", d))
                    .hint("How far the air pulls blue from red at this altitude, before an ADC")
            }
            if let r = facts.refractionArcmin {
                row("Refraction", String(format: "%.1f′", r)).hint("How much the air lifts the planet")
            }
            if let q = parallactic {
                row("Parallactic angle", String(format: "%.0f°", q))
                    .hint("The zenith's direction at the planet, from north towards east: the way the colours spread")
            }
            let near = EphemerisStore.moonIsNear(facts.moon)
            LabeledContent("Moon") {
                Text(moonText).monospacedDigit().multilineTextAlignment(.trailing).foregroundStyle(near ? Theme.run : Theme.ink)
            }
            .hint(near ? "Bright and near: expect a lighter sky and less contrast" : "Lit part, altitude and distance from the planet")
        }
        if facts.mars != nil || ["mercury", "venus"].contains(planet) {
            Section(planet.capitalized) {
                if let m = facts.mars {
                    row("Ls", String(format: "%.0f°", m.lsDeg)).hint("Mars' season: 0° is northern spring, 180° northern autumn")
                    row("Season", m.season)
                }
                if ["mercury", "venus"].contains(planet) {
                    row("Elongation", String(format: "%.0f° %@", facts.elongation.deg, facts.elongation.side))
                        .hint(facts.elongation.side == "east" ? "East of the Sun: in the evening sky" : "West of the Sun: in the morning sky")
                    if let d = PlannerTime.date(facts.dichotomy.map { $0.replacingOccurrences(of: "Z", with: ":00Z") }) {
                        row("Half lit", SeasonStrip.dayMonth.string(from: d)).hint("The next time its disc is exactly half lit")
                    }
                }
            }
        }
    }

    private var moonText: String {
        let m = facts.moon
        let alt = m.altDeg.map { $0 > 0 ? String(format: "%.0f° up", $0) : "below horizon" }
        var parts = [String(format: "%.0f %% lit", m.lit * 100)]
        if let alt { parts.append(alt) }
        parts.append(String(format: "%.0f° away", m.awayDeg))
        return parts.joined(separator: " · ")
    }

    private func row(_ k: String, _ v: String) -> some View {
        LabeledContent(k) { Text(v).monospacedDigit().multilineTextAlignment(.trailing).foregroundStyle(Theme.ink) }
    }
}

// MARK: - stars

struct StarsDTO: Decodable, Sendable { let names: [String: String]; let stars: [Int] }

struct Star: Sendable { let ra: Double; let dec: Double; let mag: Double; let bv: Double; let name: String? }

extension Star {
    static func list(_ d: StarsDTO) -> [Star] {
        let rad = Double.pi / 180
        var out: [Star] = []
        out.reserveCapacity(d.stars.count / 4)
        for i in stride(from: 0, to: d.stars.count - 3, by: 4) {
            let ra = Double(d.stars[i]) / 10 * rad, dec = Double(d.stars[i + 1]) / 10 * rad
            let mag = Double(d.stars[i + 2]) / 10, bv = Double(d.stars[i + 3]) / 100
            out.append(Star(ra: ra, dec: dec, mag: mag, bv: bv, name: d.names["\(i / 4)"]))
        }
        return out
    }

    /// Radius (points) and strength by magnitude; colour by B-V, muted.
    var radius: CGFloat { max(0.5, CGFloat(6.3 - mag) * 0.38) }
    var opacity: Double { min(1, 0.25 + (6.5 - mag) * 0.11) }
    var color: Color { bv < 0 ? Color(hex: 0xBBD0FF) : bv < 0.5 ? Color(hex: 0xEAF0FF) : bv < 1 ? Color(hex: 0xFFF0D8) : Color(hex: 0xFFD0A0) }
}

extension EphemerisStore {
    /// The catalogue is fetched once, when something first draws it.
    func loadStars() async {
        guard stars.isEmpty, !starsAsked else { return }
        starsAsked = true
        if let d: StarsDTO = try? await service.getJSON("api/ephem/stars", snake: false) { stars = Star.list(d) } else { starsAsked = false }
    }
}

// MARK: - the whole sky

/// The sky over the site at the moment: zenith in the middle, horizon at the edge, east on the left
/// (as seen looking up), with the Sun, the Moon and the planets; the shown planet has a ring.
struct WholeSkyMap: View {
    @Environment(EphemerisStore.self) private var store
    let bodies: [SkyBody]
    let time: Date
    let planet: String

    static func tint(_ name: String) -> Color {
        switch name {
        case "sun": return Color(hex: 0xFFE9A8)
        case "moon": return Color(hex: 0xD6DBE2)
        case "mars": return Color(hex: 0xE58A63)
        case "jupiter": return Color(hex: 0xE3C9A4)
        case "saturn": return Color(hex: 0xEAD59A)
        case "uranus": return Color(hex: 0x9ED8DF)
        case "neptune": return Color(hex: 0x86A8F0)
        default: return Color(hex: 0xEDE6D6)
        }
    }

    /// Local sidereal time in radians (IAU 1982 mean, to a second: plenty for a map).
    static func sidereal(_ t: Date, lonDeg: Double) -> Double {
        let d = t.timeIntervalSince1970 / 86400 + 2440587.5 - 2451545.0
        let deg = (280.46061837 + 360.98564736629 * d + lonDeg).truncatingRemainder(dividingBy: 360)
        return deg * .pi / 180
    }

    /// Altitude and azimuth (radians) of a place on the sky.
    static func altaz(ra: Double, dec: Double, lst: Double, lat: Double) -> (Double, Double) {
        let h = lst - ra
        let alt = asin(sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos(h))
        let az = atan2(-cos(dec) * sin(h), sin(dec) * cos(lat) - cos(dec) * sin(lat) * cos(h))
        return (alt, az)
    }

    var body: some View {
        VStack(spacing: 6) {
            Canvas { ctx, size in draw(ctx, size) }
                .frame(width: 230, height: 230)
                .frame(maxWidth: .infinity)
            Text(caption).font(.caption).foregroundStyle(.secondary).monospacedDigit()
        }
        .task { await store.loadStars() }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Whole-sky map. \(caption)")
    }

    private var caption: String {
        guard let p = bodies.first(where: { $0.name == planet }) else { return "" }
        return p.alt > 0 ? String(format: "%@ %.0f° up, ", planet.capitalized, p.alt) + compass(p.az) : "\(planet.capitalized) is below the horizon"
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize) {
        let c = CGPoint(x: size.width / 2, y: size.height / 2), r = min(size.width, size.height) / 2 - 16
        func place(_ alt: Double, _ az: Double) -> CGPoint {   // degrees; east on the left
            let q = CGFloat((90 - alt) / 90) * r, a = az * .pi / 180
            return CGPoint(x: c.x - q * CGFloat(sin(a)), y: c.y - q * CGFloat(cos(a)))
        }
        func circle(_ p: CGPoint, _ q: CGFloat) -> Path { Path(ellipseIn: CGRect(x: p.x - q, y: p.y - q, width: 2 * q, height: 2 * q)) }
        let sun = bodies.first { $0.name == "sun" }?.alt ?? -90
        let day = max(0, min(1, (sun + 18) / 18))   // 0 night, 1 day
        ctx.fill(circle(c, r), with: .color(Color(hex: 0x0B0F14)))
        ctx.fill(circle(c, r), with: .color(Color(hex: 0x4A6A90).opacity(0.55 * day)))
        for a in [30.0, 60.0] { ctx.stroke(circle(c, CGFloat((90 - a) / 90) * r), with: .color(.white.opacity(0.09)), lineWidth: 1) }
        ctx.stroke(circle(c, CGFloat((90 - store.minAlt) / 90) * r), with: .color(Theme.runOnPlate.opacity(0.5)),
                   style: StrokeStyle(lineWidth: 1, dash: [3, 4]))
        if day < 0.9, let site = store.plan?.site {
            let lst = Self.sidereal(time, lonDeg: site.lon), lat = site.lat * .pi / 180
            for s in store.stars where s.mag < 5 {
                let (alt, az) = Self.altaz(ra: s.ra, dec: s.dec, lst: lst, lat: lat)
                guard alt > 0 else { continue }
                let p = place(alt * 180 / .pi, az * 180 / .pi)
                ctx.fill(circle(p, max(0.4, s.radius * 0.5)), with: .color(s.color.opacity(s.opacity * (1 - day))))
            }
        }
        ctx.stroke(circle(c, r), with: .color(Theme.line), lineWidth: 1)
        for (t, az) in [("N", 0.0), ("E", 90.0), ("S", 180.0), ("W", 270.0)] {
            ctx.draw(Text(t).font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.muted), at: place(-9, az))
        }
        // the shown planet first; a name moves to a free side of its dot, or stays away
        var taken: [CGRect] = []
        for b in bodies.filter({ $0.alt > 0 }).sorted(by: { a, b in a.name == planet && b.name != planet }) {
            let p = place(b.alt, b.az), shown = b.name == planet
            ctx.fill(circle(p, b.name == "sun" || b.name == "moon" ? 5 : 3), with: .color(Self.tint(b.name)))
            if shown { ctx.stroke(circle(p, 7), with: .color(Theme.astro), lineWidth: 1.5) }
            let name = ctx.resolve(Text(b.name.capitalized).font(.system(size: 9, weight: shown ? .semibold : .regular)).foregroundStyle(Theme.skyInk))
            let s = name.measure(in: size), side = s.width / 2 + 9
            let spots = [CGPoint(x: p.x, y: p.y + 13), CGPoint(x: p.x, y: p.y - 13), CGPoint(x: p.x + side, y: p.y), CGPoint(x: p.x - side, y: p.y)]
            func box(_ q: CGPoint) -> CGRect { CGRect(x: q.x - s.width / 2, y: q.y - s.height / 2, width: s.width, height: s.height) }
            taken.append(CGRect(x: p.x - 5, y: p.y - 5, width: 10, height: 10))
            let own = taken.count - 1
            if let q = spots.first(where: { q in hypot(q.x - c.x, q.y - c.y) < r - 4 && !taken.enumerated().contains { $0.offset != own && $0.element.intersects(box(q)) } }) {
                taken.append(box(q))
                ctx.draw(name, at: q)
            }
        }
    }
}
