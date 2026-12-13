import SwiftUI

// The planner's answer first (docs/design/ephemeris-audit.md §3): can this planet be imaged this
// night, when, and how high; the moment's own state; what happens next. All from data the planner
// already has (the night's samples, the moment, the events, the season).

struct PlannerVerdict: Equatable {
    let observable: Bool
    /// "9.7 h observable" / "Not observable this night"
    let title: String
    /// The window ("19:40 – 05:13 UT · 20:40 – 06:13 local"), or why not.
    let line: String
    /// The best moment, or how high it gets in darkness.
    let detail: String
}

extension PlannerTime {
    /// "09:04" rounded to the minute, UT or local.
    static func hm(_ d: Date, local: Bool = false) -> String {
        let r = Date(timeIntervalSince1970: (d.timeIntervalSince1970 / 60).rounded() * 60)
        return (local ? localHM : utHM).string(from: r)
    }
}

extension EphemerisStore {
    /// Kasten & Young (1989), as the service's sky.airmass.
    static func airmass(_ alt: Double) -> Double? {
        alt <= 0 ? nil : 1 / (sin(alt * .pi / 180) + 0.50572 * pow(alt + 6.07995, -1.6364))
    }

    var sunLimit: Double { plan?.sunLimitDeg ?? -12 }
    var minAlt: Double { plan?.minAltDeg ?? 20 }

    private var observableSpans: [(Date, Date)] {
        (plan?.observable ?? []).compactMap { iv in
            guard let a = PlannerTime.date(iv.start), let b = PlannerTime.date(iv.end) else { return nil }
            return (a, b)
        }
    }

    /// The highest sample inside the observable stretches.
    var bestObservable: NightPoint? {
        let spans = observableSpans
        return plannerPoints.filter { p in spans.contains { p.t >= $0.0 && p.t <= $0.1 } }.max { $0.alt < $1.alt }
    }

    /// The highest sample while the Sun is below the night's limit (planet above the horizon).
    var bestDark: NightPoint? {
        plannerPoints.filter { $0.sunAlt <= sunLimit && $0.alt > 0 }.max { $0.alt < $1.alt }
    }

    /// The highest sample before sunrise / after sunset (twilight allowed), for nights with no dark sky on the planet.
    var bestTwilight: NightPoint? {
        plannerPoints.filter { $0.sunAlt <= -0.8333 && $0.alt > 0 }.max { $0.alt < $1.alt }
    }

    /// Where the moment goes on a night with nothing observable: the highest point in darkness, else in
    /// twilight, else the highest point (never daylight while there is a choice; audit F2).
    var bestUnobservable: NightPoint? { bestDark ?? bestTwilight }

    var verdict: PlannerVerdict? {
        guard let p = plan, !p.needsSite else { return nil }
        let name = p.planet.capitalized
        let spans = observableSpans
        let hours = (p.observableMinutes ?? 0) / 60
        if hours > 0, !spans.isEmpty {
            let ut = spans.map { "\(PlannerTime.hm($0.0)) – \(PlannerTime.hm($0.1))" }.joined(separator: ", ")
            let loc = spans.map { "\(PlannerTime.hm($0.0, local: true)) – \(PlannerTime.hm($0.1, local: true))" }.joined(separator: ", ")
            let title = hours < 1 ? "\(Int((hours * 60).rounded())) min observable" : String(format: "%.1f h observable", hours)
            var detail = ""
            if let b = bestObservable {
                detail = "Best \(PlannerTime.hm(b.t)) UT · \(Int(b.alt.rounded()))°"
                if let x = Self.airmass(b.alt) { detail += String(format: " · airmass %.2f", x) }
            }
            return PlannerVerdict(observable: true, title: title, line: "\(ut) UT · \(loc) local", detail: detail)
        }
        let maxAlt = p.maxAltDeg ?? -90
        let line: String
        if maxAlt <= 0 {
            line = "\(name) stays below the horizon"
        } else if let t = PlannerTime.date(p.maxAltTime) {
            let sun = plannerPoints.min { abs($0.t.timeIntervalSince(t)) < abs($1.t.timeIntervalSince(t)) }?.sunAlt ?? -90
            let at = "Highest \(Int(maxAlt.rounded()))° at \(PlannerTime.hm(t)) UT"
            if sun > -0.8333 { line = at + String(format: ", in daylight (Sun %+.0f°)", sun) }
            else if sun > sunLimit { line = at + String(format: ", in twilight (Sun %.0f°)", sun) }
            else { line = at + ", below the \(Int(minAlt))° limit" }
        } else {
            line = "Highest \(Int(maxAlt.rounded()))°"
        }
        var detail = "Limit \(Int(minAlt))°, Sun below \(Int(sunLimit))°"
        if maxAlt > 0 {
            if let d = bestDark, abs(d.alt - maxAlt) > 0.5 {
                detail = "In darkness it reaches \(Int(d.alt.rounded()))° at \(PlannerTime.hm(d.t)) UT · limit \(Int(minAlt))°"
            } else if bestDark == nil, let t = bestTwilight {
                detail = "Up only in twilight or daylight: \(Int(t.alt.rounded()))° at \(PlannerTime.hm(t.t)) UT (Sun \(Int(t.sunAlt.rounded()))°)"
            } else if bestDark == nil {
                detail = "Up only in daylight"
            }
        }
        return PlannerVerdict(observable: false, title: "Not observable this night", line: line, detail: detail)
    }

    /// Settings → Site saved or cleared: everything the planner drew for the old site is made again
    /// (the cache keys name the site as "default", so they would not change by themselves).
    func siteChanged() async {
        guard plannerSite == "default" else { return }   // the self-test's own site stays
        eventsKey = ""; stripKey = ""; seasonKey = ""; discKey = ""
        events = nil
        let first = plan == nil || plan?.needsSite == true
        await loadNight(force: true, tonight: first)
    }

    /// What is wrong with the moment shown, if anything (a badge on the disc).
    var momentWarning: String? {
        guard let s = moment?.sky else { return nil }
        if s.altDeg < 0 { return "Below the horizon at this moment" }
        if s.sunAltDeg > -0.8333 { return String(format: "Daylight · Sun %+.0f° at this moment", s.sunAltDeg) }
        if s.altDeg < minAlt { return String(format: "Low · %.0f° (limit %.0f°)", s.altDeg, minAlt) }
        if s.sunAltDeg > sunLimit { return String(format: "Twilight · Sun %.0f°", s.sunAltDeg) }
        return nil
    }

    /// The next events from the moment on (ongoing ones first), of the kinds chosen.
    func nextEvents(_ n: Int) -> [EventDTO] {
        let evs = (events?.events ?? []).filter { eventKinds.contains($0.kind) }
        return Array(evs.filter { ($0.endDate ?? $0.startDate ?? .distantPast) >= cursor }
            .sorted { ($0.startDate ?? .distantPast) < ($1.startDate ?? .distantPast) }
            .prefix(n))
    }

    /// The first night after the shown one with any observable time (season strip), or nil.
    var nextObservableNight: SeasonNightDTO? {
        (season?.nights ?? []).first { $0.night > nightString && $0.observableH > 0 }
    }
}

/// Compass point of an azimuth: "176° S".
func compass(_ az: Double) -> String {
    let pts = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return pts[Int(((az.truncatingRemainder(dividingBy: 360) + 360) / 22.5).rounded()) % 16]
}

/// The stage's header: the verdict in large type, then the night's times on one line.
struct VerdictHeader: View {
    @Environment(EphemerisStore.self) private var store

    var body: some View {
        let p = store.plan
        VStack(alignment: .leading, spacing: 3) {
            if let v = store.verdict {
                Text(v.title)
                    .font(Theme.brand(26, .semibold))
                    .foregroundStyle(v.observable ? Theme.ink : Theme.run)
                Text(v.line).font(Theme.brand(14)).monospacedDigit().foregroundStyle(Theme.ink)
                Text(v.detail).font(.callout).monospacedDigit().foregroundStyle(.secondary)
            }
            ViewThatFits(in: .horizontal) {
                facts(p, local: true)
                facts(p, local: false)
            }
            .padding(.top, 6)
        }
        .lineLimit(1)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 10)
        .accessibilityElement(children: .combine)
    }

    private func facts(_ p: NightPlanDTO?, local: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 18) {
            fact("Sunset", PlannerTime.date(p?.sunset), local: local)
            if let d = p?.dark, let a = PlannerTime.date(d.start), let b = PlannerTime.date(d.end) {
                factText("Dark", "\(PlannerTime.hm(a))–\(PlannerTime.hm(b))",
                         local ? "\(PlannerTime.hm(a, local: true))–\(PlannerTime.hm(b, local: true))" : nil)
                    .hint(String(format: "Sun below %g°", p?.sunLimitDeg ?? -12))
            } else {
                factText("Dark", "none", nil).hint(String(format: "The Sun never gets below %g°", p?.sunLimitDeg ?? -12))
            }
            fact("Rises", PlannerTime.date(p?.planetRise), local: local)
            fact("Transit", PlannerTime.date(p?.planetTransit), local: local)
            fact("Sets", PlannerTime.date(p?.planetSet), local: local)
        }
        .fixedSize()
    }

    @ViewBuilder
    private func fact(_ name: String, _ d: Date?, local: Bool) -> some View {
        if let d {
            factText(name, PlannerTime.hm(d), local ? PlannerTime.hm(d, local: true) : nil)
        } else {
            factText(name, "—", nil)
        }
    }

    private func factText(_ name: String, _ ut: String, _ loc: String?) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 5) {
            Text(name).font(.caption).foregroundStyle(.secondary)
            Text(ut == "—" || ut == "none" ? ut : ut + " UT").font(.callout.weight(.medium)).monospacedDigit()
            if let loc { Text(loc).font(.caption).foregroundStyle(.secondary).monospacedDigit() }
        }
    }
}

/// An amber note on the disc when the moment is not a good one to image.
struct MomentBadge: View {
    let text: String

    var body: some View {
        Label(text, systemImage: "exclamationmark.triangle.fill")
            .font(.caption.weight(.medium))
            .foregroundStyle(Theme.runOnPlate)
            .padding(.horizontal, 8).padding(.vertical, 4)
            .background(Theme.runOnPlate.opacity(0.16), in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.runOnPlate.opacity(0.45), lineWidth: 1))
    }
}
