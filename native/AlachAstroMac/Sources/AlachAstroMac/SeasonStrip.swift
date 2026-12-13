import Charts
import SwiftUI

// MARK: - the season strip (Ephemeris E6, docs/design/ephemeris-visual.md §3.1 item 5; GET /api/ephem/season)
//
// A year around the shown night, night by night: how big the planet is, how long it can be imaged
// in the dark, how high it transits and (Saturn) how open the rings are. It helps choose which
// weeks to image; a click opens that night in the planner.

struct SeasonNightDTO: Decodable, Sendable {
    let night: String
    let transit: String?
    let transitAltDeg: Double?
    let bestAltDeg: Double?
    let observableH: Double
    let darkH: Double
    let diameterArcsec: Double
    let phaseDeg: Double
    let illuminated: Double
    let ringBDeg: Double?
    let elongationDeg: Double
}

struct SeasonDTO: Decodable, Sendable {
    let planet: String
    let needsSite: Bool
    let from: String?
    let nights: [SeasonNightDTO]?
}

extension EphemerisStore {
    /// The strip starts on the 1st of the month before the shown night and runs a year, so
    /// stepping through nights reloads it only once a month.
    var seasonFrom: Date {
        let cal = Self.utcCalendar
        let back = cal.date(byAdding: .month, value: -1, to: night) ?? night
        return cal.date(from: cal.dateComponents([.year, .month], from: back)) ?? back
    }

    static let utcCalendar: Calendar = {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC")!
        return c
    }()

    func loadSeason() async {
        guard plan?.needsSite == false else { season = nil; return }
        let from = PlannerTime.day.string(from: seasonFrom)
        let key = "\(planet)|\(from)|\(plannerSite)"
        guard key != seasonKey else { return }
        seasonKey = key
        do {
            let s: SeasonDTO = try await service.getJSON("api/ephem/season",
                                                         ["planet": planet, "from": from, "days": "365", "site": plannerSite])
            guard seasonKey == key else { return }
            season = s
        } catch {
            guard seasonKey == key else { return }
            seasonKey = ""
            season = nil
        }
    }
}

/// Four small charts on one date axis; the shown night is a rule, a click opens a night.
struct SeasonStrip: View {
    @Environment(EphemerisStore.self) private var store
    let data: SeasonDTO
    @State private var hover: Date?

    private struct Point: Identifiable {
        let id: Date
        let value: Double
        let good: Bool   // observable at all that night
    }

    private var nights: [(Date, SeasonNightDTO)] {
        (data.nights ?? []).compactMap { n in PlannerTime.day.date(from: n.night).map { ($0, n) } }
    }

    var body: some View {
        let ns = nights
        VStack(alignment: .leading, spacing: 6) {
            row("Diameter", unit: "″", ns.map { Point(id: $0.0, value: $0.1.diameterArcsec, good: $0.1.observableH > 0) },
                format: "%.1f")
            row("Observable", unit: " h", ns.map { Point(id: $0.0, value: $0.1.observableH, good: $0.1.observableH > 0) },
                format: "%.1f", floor: 0)
            row("Transit altitude", unit: "°", ns.map { Point(id: $0.0, value: $0.1.transitAltDeg ?? 0, good: $0.1.observableH > 0) },
                format: "%.0f", axis: data.planet != "saturn")
            if data.planet == "saturn" {
                // how open the rings are: |B| up = wider open; the face seen is named in the value
                let face = (ns.first { abs($0.0.timeIntervalSince(shown)) < 43_200 }?.1.ringBDeg ?? 0) < 0 ? " south" : " north"
                row("Ring opening |B|", unit: "°" + face, ns.map { Point(id: $0.0, value: abs($0.1.ringBDeg ?? 0), good: $0.1.observableH > 0) },
                    format: "%.1f", axis: true)
            }
            readout(ns)
        }
    }

    private var shown: Date { store.night }

    /// English month names like the rest of the app (the chart's own labels follow the system language)
    static let dayMonth: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "EEE d MMM yyyy"
        return f
    }()

    static let month: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "MMM"
        return f
    }()

    /// Hovering: that night's values. Otherwise, on a night with nothing observable, the next one that has
    /// some, as a link (audit F14, F15); the values of the shown night are already on the rows.
    @ViewBuilder
    private func readout(_ ns: [(Date, SeasonNightDTO)]) -> some View {
        if hover == nil {
            if (store.plan?.observableMinutes ?? 1) <= 0 {
                if let n = store.nextObservableNight, let d = PlannerTime.day.date(from: n.night) {
                    Button {
                        store.night = d
                        Task { await store.loadNight() }
                    } label: {
                        Text("Next observable night: \(Self.dayMonth.string(from: d))\(String(format: " (%.1f h)", n.observableH))")
                            .font(.caption.weight(.medium)).foregroundStyle(Theme.run)
                    }
                    .buttonStyle(.plain)
                    .hint("Open that night")
                } else {
                    Text("Not observable in the coming year").font(.caption.weight(.medium)).foregroundStyle(Theme.run)
                }
            }
        } else if let at = hover,
                  let n = ns.min(by: { abs($0.0.timeIntervalSince(at)) < abs($1.0.timeIntervalSince(at)) }) {
            let opp = abs(n.1.elongationDeg) > 170 ? " · near opposition" : ""
            Text("\(PlannerTime.day.string(from: n.0)): \(String(format: "%.1f″", n.1.diameterArcsec)), "
                 + "\(String(format: "%.1f h", n.1.observableH)) observable, transit \(String(format: "%.0f°", n.1.transitAltDeg ?? 0))\(opp)")
                .font(.caption).foregroundStyle(.secondary).lineLimit(2)
        }
    }

    private func row(_ title: String, unit: String, _ pts: [Point], format: String, floor: Double? = nil, axis: Bool = false) -> some View {
        let lo = pts.map(\.value).min() ?? 0, hi = pts.map(\.value).max() ?? 1
        let pad = max((hi - lo) * 0.12, 0.05)
        let domain = (floor ?? (lo - pad))...(hi + pad)
        let now = pts.min(by: { abs($0.id.timeIntervalSince(shown)) < abs($1.id.timeIntervalSince(shown)) })
        return VStack(alignment: .leading, spacing: 1) {
            HStack {
                Text(title).font(.caption).foregroundStyle(.secondary)
                Spacer()
                if let n = now {
                    Text(String(format: format, n.value) + unit).font(.caption.monospacedDigit())
                }
            }
            Chart {
                ForEach(pts) { p in
                    AreaMark(x: .value("Night", p.id), yStart: .value("", domain.lowerBound), yEnd: .value(title, p.value))
                        .foregroundStyle(Theme.ink.opacity(0.13))
                        .interpolationMethod(.monotone)
                    LineMark(x: .value("Night", p.id), y: .value(title, p.value))
                        .foregroundStyle(Theme.ink.opacity(0.75))
                        .lineStyle(StrokeStyle(lineWidth: 1.2))
                        .interpolationMethod(.monotone)
                }
                RuleMark(x: .value("Shown", shown)).foregroundStyle(Theme.astro).lineStyle(StrokeStyle(lineWidth: 1))
                if let h = hover {
                    RuleMark(x: .value("Hover", h)).foregroundStyle(Theme.ink.opacity(0.35))
                }
            }
            .chartYScale(domain: domain)
            .chartYAxis(.hidden)
            .chartXAxis {
                if axis {
                    AxisMarks(values: .stride(by: .month, count: 2)) { v in
                        AxisGridLine().foregroundStyle(Theme.line)
                        AxisValueLabel {
                            if let d = v.as(Date.self) { Text(Self.month.string(from: d)) }
                        }
                    }
                }
            }
            .chartLegend(.hidden)
            .frame(height: axis ? 50 : 34)
            .chartOverlay { proxy in
                GeometryReader { geo in
                    Rectangle().fill(.clear).contentShape(Rectangle())
                        .onContinuousHover { phase in
                            switch phase {
                            case .active(let p):
                                let x = p.x - (proxy.plotFrame.map { geo[$0].origin.x } ?? 0)
                                hover = proxy.value(atX: x, as: Date.self)
                            case .ended: hover = nil
                            }
                        }
                        .onTapGesture { p in
                            let x = p.x - (proxy.plotFrame.map { geo[$0].origin.x } ?? 0)
                            guard let d = proxy.value(atX: x, as: Date.self) else { return }
                            let day = EphemerisStore.utcCalendar.startOfDay(for: d)
                            store.night = day
                            Task { await store.loadNight() }
                        }
                }
            }
        }
        .hint("A year around this night. Click a date to open that night")
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(title) over the season")
    }
}
