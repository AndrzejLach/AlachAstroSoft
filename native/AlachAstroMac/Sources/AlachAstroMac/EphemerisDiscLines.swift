import AppKit
import SwiftUI

// What is drawn over the Ephemeris disc on request (axis, degree grid, moon orbits, real stars), the
// night played as a film, and Save picture: docs/design/ephemeris-from-web.md, P4.

struct OverlayMark: Decodable, Sendable, Hashable { let text: String; let x: Double; let y: Double }
struct OverlayAxis: Decodable, Sendable { let lines: [[[Double]]]; let ends: [OverlayMark] }
struct OverlayOrbit: Decodable, Sendable { let name: String; let front: [[[Double]]]; let back: [[[Double]]] }
struct DiscOverlays: Decodable, Sendable {
    let axis: OverlayAxis
    let gridLabels: [OverlayMark]
    let orbits: [OverlayOrbit]
    enum CodingKeys: String, CodingKey { case axis, orbits, gridLabels = "grid_labels" }
}

enum DiscLine: String, CaseIterable {
    case axis, grid, orbits, stars
    var title: String {
        switch self {
        case .axis: return "Axis"
        case .grid: return "Degree grid"
        case .orbits: return "Moon orbits"
        case .stars: return "Stars"
        }
    }
}

extension EphemerisStore {
    static let playSeconds = 15.0

    /// Zoom steps for this planet: out to about 70 degrees, a constellation and its neighbours
    /// (at 0.001 the view is about as many degrees wide as the disc has arcseconds).
    var discZoomSteps: [Double] {
        let eq = moment?.geometry["diam eq\""]?.double ?? 10
        return Self.discZooms.filter { eq * 0.001 / $0 <= 70 }
    }

    /// The stretch that Play runs through: the observable time, else sunset to sunrise, else the night.
    var playRange: (Date, Date)? {
        if let f = plan?.observable?.first, let l = plan?.observable?.last,
           let a = PlannerTime.date(f.start), let b = PlannerTime.date(l.end), a < b { return (a, b) }
        if let a = PlannerTime.date(plan?.sunset), let b = PlannerTime.date(plan?.sunrise), a < b { return (a, b) }
        return nightRange.map { ($0.lowerBound, $0.upperBound) }
    }

    /// Runs the moment through the night in 15 s from where it stands; any other move of the moment stops it.
    func togglePlay() {
        if playTask != nil { stopPlay(); return }
        guard let (a, b) = playRange else { return }
        momentTask?.cancel()
        if cursor < a || cursor >= b.addingTimeInterval(-300) { cursor = a }
        let from = cursor, t0 = Date(), rate = b.timeIntervalSince(a) / Self.playSeconds
        playing = true
        playTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(40))
                guard let self, !Task.isCancelled else { return }
                let t = min(from.addingTimeInterval(Date().timeIntervalSince(t0) * rate), b)
                self.cursor = t
                if t >= b { self.stopPlay(); return }
            }
        }
    }

    /// Stops where it is and draws the sharp picture there.
    func stopPlay() {
        guard playTask != nil else { return }
        playTask?.cancel()
        playTask = nil
        playing = false
        scheduleMoment()
    }

    func setLine(_ l: DiscLine, _ on: Bool) {
        if on { discLines.insert(l.rawValue) } else { discLines.remove(l.rawValue) }
    }

    /// The disc at the moment as a PNG with planet, time and site under it.
    func pictureData(size: Int = 1600) async throws -> Data {
        let m = simMoment
        var body: [String: JSONValue] = [
            "planet": .string(m.planet), "time": .string(m.time), "orientation": .string(m.orientation),
            "size": .number(Double(size)), "zoom": .number(1), "texture": .string("auto"), "rings": .string("auto"), "moons": .bool(true),
        ]
        if let r = sessionRoot() { body["session"] = .string(r) }
        let r: SimMomentReply = try await service.postJSON("api/simulate/moment", body, snake: false)
        guard let img = NSImage(contentsOfFile: r.simPng)?.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let foot = size / 14
        guard let ctx = CGContext(data: nil, width: size, height: size + foot, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
            throw CocoaError(.fileWriteUnknown)
        }
        ctx.setFillColor(.black)
        ctx.fill(CGRect(x: 0, y: 0, width: size, height: size + foot))
        ctx.draw(img, in: CGRect(x: 0, y: foot, width: size, height: size))
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
        let fs = CGFloat(foot) * 0.34
        let font = NSFont(name: "Geist", size: fs) ?? .systemFont(ofSize: fs)
        let ink: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: NSColor(hex: 0xC9D1E6)]
        let left = NSAttributedString(string: pictureCaption, attributes: ink)
        let right = NSAttributedString(string: "AlachAstroSoft", attributes: ink)
        let y = (CGFloat(foot) - left.size().height) / 2 + CGFloat(foot) * 0.15
        left.draw(at: NSPoint(x: fs * 1.5, y: y))
        right.draw(at: NSPoint(x: CGFloat(size) - right.size().width - fs * 1.5, y: y))
        NSGraphicsContext.restoreGraphicsState()
        guard let out = ctx.makeImage(), let png = NSBitmapImageRep(cgImage: out).representation(using: .png, properties: [:]) else {
            throw CocoaError(.fileWriteUnknown)
        }
        return png
    }

    /// The site to a tenth of a degree: enough to say where, not the observer's address.
    var pictureCaption: String {
        var s = "\(planet.capitalized) · \(PlannerTime.day.string(from: cursor)) \(PlannerTime.hm(cursor)) UT"
        if let p = plan?.site {
            s += String(format: " · %.1f° %@ %.1f° %@", abs(p.lat), p.lat < 0 ? "S" : "N", abs(p.lon), p.lon < 0 ? "W" : "E")
        }
        return s
    }

    func savePicture() async {
        let name = "\(planet)-\(PlannerTime.day.string(from: cursor))-\(PlannerTime.hm(cursor).replacingOccurrences(of: ":", with: ""))UT.png"
        do {
            let data = try await pictureData()
            guard let path = chooseSave(name: name, types: ["png"]) else { return }
            try data.write(to: URL(fileURLWithPath: path))
        } catch { plannerError = error.localizedDescription }
    }
}

/// Axis, grid and orbits in the picture's pixels. While the globe stands in for the picture (time
/// dragged, night played) the grid would lag behind the surface, so only the axis and orbits stay.
struct DiscLinesView: View {
    let d: SimMomentReply
    let lines: Set<String>
    let live: Bool
    let names: Bool           // the feature names letter the poles already
    let radius: CGFloat       // of the globe, in points
    let origin: CGPoint
    let k: CGFloat

    var body: some View {
        Canvas { ctx, size in
            func at(_ x: Double, _ y: Double) -> CGPoint { CGPoint(x: origin.x + CGFloat(x + 0.5) * k, y: origin.y + CGFloat(y + 0.5) * k) }
            func path(_ ls: [[[Double]]]) -> Path {
                var p = Path()
                for l in ls { p.addLines(l.compactMap { $0.count == 2 ? at($0[0], $0[1]) : nil }) }
                return p
            }
            func label(_ t: String, _ p: CGPoint, _ c: Color, _ size: CGFloat = 10) {
                var c2 = ctx
                c2.addFilter(.shadow(color: .black, radius: 2))
                c2.draw(Text(t).font(.system(size: size, weight: .medium)).foregroundStyle(c), at: p)
            }
            let ink = Theme.astroOnPlate
            if lines.contains("orbits"), let o = d.overlays?.orbits {
                for m in o {
                    let c = EventTint.moon(m.name)
                    ctx.stroke(path(m.back), with: .color(c.opacity(0.35)), style: StrokeStyle(lineWidth: 1, dash: [2, 4]))
                    ctx.stroke(path(m.front), with: .color(c.opacity(0.7)), lineWidth: 1)
                }
            }
            if lines.contains("grid"), !live {
                ctx.stroke(path(d.outlines.graticule), with: .color(ink.opacity(0.35)), lineWidth: 0.7)
                if radius > 110 {   // else they pile up
                    for l in d.overlays?.gridLabels ?? [] { label(l.text, at(l.x, l.y), ink) }
                }
            }
            if lines.contains("axis"), let a = d.overlays?.axis {
                ctx.stroke(path(a.lines), with: .color(ink.opacity(0.9)), lineWidth: 1.4)
                for e in a.ends where !names || live || !(d.features ?? []).contains(where: { $0.name == e.text }) {
                    label(e.text, at(e.x, e.y), ink, 12)
                }
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// The real stars around the planet at the picture's own scale and turn (they appear when zoomed
/// far out: at 1x the view is an arcminute wide).
struct DiscStars: View {
    let stars: [Star]
    let ra: Double            // the planet's J2000 place, degrees
    let dec: Double
    let rotationDeg: Double   // celestial north, counter-clockwise from up
    let mirrored: Bool
    let pxPerRadian: CGFloat
    let centre: CGPoint
    let clear: CGFloat        // no star closer than this: the planet and its rings

    var body: some View {
        Canvas { ctx, size in
            let r0 = ra * .pi / 180, d0 = dec * .pi / 180, th = rotationDeg * .pi / 180
            let reach = Double(hypot(size.width, size.height) / pxPerRadian) + 0.01
            for s in stars {
                let cosc = sin(d0) * sin(s.dec) + cos(d0) * cos(s.dec) * cos(s.ra - r0)
                let c = acos(min(max(cosc, -1), 1))
                guard c < reach else { continue }
                let q = c < 1e-7 ? 1 : c / sin(c)   // azimuthal equidistant
                let e = q * cos(s.dec) * sin(s.ra - r0)
                let n = q * (cos(d0) * sin(s.dec) - sin(d0) * cos(s.dec) * cos(s.ra - r0))
                let u = mirrored ? e : -e
                let x = centre.x + CGFloat(u * cos(th) - n * sin(th)) * pxPerRadian
                let y = centre.y - CGFloat(u * sin(th) + n * cos(th)) * pxPerRadian
                guard hypot(x - centre.x, y - centre.y) > clear, x > -5, y > -5, x < size.width + 5, y < size.height + 5 else { continue }
                let r = max(s.radius, 0.8)
                ctx.fill(Path(ellipseIn: CGRect(x: x - r, y: y - r, width: 2 * r, height: 2 * r)), with: .color(s.color.opacity(max(s.opacity, 0.45))))
                if let name = s.name {
                    ctx.draw(Text(name).font(.system(size: 10)).foregroundStyle(Theme.skyInk.opacity(0.55)),
                             at: CGPoint(x: x + r + 5, y: y), anchor: .leading)
                }
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}
