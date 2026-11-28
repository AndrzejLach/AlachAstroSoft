import AppKit

/// Self-test checks for the tabs after Measure (run by `SelfTest` on the measured session).
@MainActor enum TabTests {
    typealias Test = @MainActor (AppModel, String) async -> Void
    static var all: [(AppTab, Test)] { [(.ephemeris, ephemeris)] }

    static func check(_ c: Bool, _ what: String) { SelfTest.check(c, what) }

    static func utc(_ s: String) -> Date {
        let f = ISO8601DateFormatter()
        f.timeZone = TimeZone(identifier: "UTC")
        return f.date(from: s + "Z")!
    }

    static func ephemeris(_ app: AppModel, _ folder: String) async {
        let e = app.ephemeris
        await e.loadDefaults()
        e.planet = "saturn"; e.site = "geo"; e.step = "30m"; e.moons = true
        e.start = utc("2026-11-08T20:00:00"); e.end = utc("2026-11-08T21:00:00")
        await e.compute()
        check(e.geometry.rows.count == 3 && e.geometry.cols.prefix(2) == ["planet", "utc"],
              "ephemeris: 3 geometry rows (\(e.geometry.rows.count))")
        check(!e.moonTable.rows.isEmpty, "ephemeris: moon offsets (\(e.moonTable.rows.count) rows)")
        let utcCol = e.geometry.cols.firstIndex(of: "utc")!
        e.sort = [ColumnComparator(column: utcCol, order: .reverse)]
        check(e.geometry.rows.first?.cells[utcCol].string == "2026-11-08T21:00:00", "ephemeris: sort by column")
        check(e.tsv(Set(e.geometry.rows.map(\.id))).hasPrefix("planet\tutc"), "ephemeris: copy as TSV")
        e.step = "x"
        await e.compute()
        check(e.error != nil, "ephemeris: bad step reported")
        e.step = "10m"; e.error = nil
    }
}

/// Puts a tab into a representative state for screenshots.
@MainActor enum TabDemo {
    static func prepare(_ tab: AppTab, app: AppModel, env: [String: String]) async {
        switch tab {
        case .ephemeris:
            let e = app.ephemeris
            await e.loadDefaults()
            e.planet = "saturn"; e.step = "10m"
            e.start = TabTests.utc("2026-11-08T20:30:00"); e.end = TabTests.utc("2026-11-08T22:30:00")
            await e.compute()
        default: break
        }
    }
}
