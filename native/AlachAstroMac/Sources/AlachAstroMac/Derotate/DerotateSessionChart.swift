import AppKit
import Charts
import SwiftUI

/// Score chart (stacks in/out, window, reference, altitude); the recommendation is in the options.
struct SessionPanel: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        SessionChartView()
            .frame(minWidth: 200)
            .padding(12)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 14))
            .padding(12)
    }
}

struct SessionChartView: View {
    @Environment(DerotateStore.self) private var store

    var body: some View {
        if let a = store.analysis, !a.points.isEmpty {
            let alts = a.points.compactMap(\.alt)
            let altMax = max(alts.max() ?? 90, 1)
            Chart {
                if let ref = store.refMinutes {
                    let half = store.windowMin / 2
                    RectangleMark(xStart: .value("from", ref - half), xEnd: .value("to", ref + half), yStart: .value("lo", 0), yEnd: .value("hi", 105))
                        .foregroundStyle(Theme.astro.opacity(0.12))
                    RuleMark(x: .value("Reference", ref))
                        .foregroundStyle(Theme.astro)
                        .lineStyle(StrokeStyle(lineWidth: 1.5))
                }
                if let rec = a.card {
                    RuleMark(x: .value("Recommended", rec.referenceMin))
                        .foregroundStyle(Theme.run.opacity(0.9))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                        .annotation(position: .top, alignment: .leading) {
                            Text("rec \(rec.referenceLabel)").font(.caption2).foregroundStyle(Theme.run)
                        }
                }
                ForEach(a.points.filter { $0.alt != nil }) { p in
                    LineMark(x: .value("min", p.min), y: .value("Altitude", p.alt! / altMax * 100), series: .value("s", "alt"))
                        .foregroundStyle(.secondary.opacity(0.6))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [2, 2]))
                }
                ForEach(a.points) { p in
                    PointMark(x: .value("min", p.min), y: .value("Score", p.score))
                        .symbol(p.in ? .circle : .circle)
                        .symbolSize(p.in ? 60 : 40)
                        .foregroundStyle(p.in ? Theme.astro : Color.secondary.opacity(0.5))
                        .opacity(p.measured ? 1 : 0.4)
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Session: sharpness and altitude of every stack over the night")
            .accessibilityValue("\(a.points.count) stacks")
            .chartYScale(domain: 0...105)
            .chartYAxis {
                AxisMarks(position: .leading, values: [0, 25, 50, 75, 100]) { v in
                    AxisGridLine(); AxisValueLabel { Text("\(v.as(Int.self) ?? 0)") }
                }
                AxisMarks(position: .trailing, values: [0, 50, 100]) { v in
                    AxisValueLabel { Text(String(format: "%.0f°", Double(v.as(Int.self) ?? 0) / 100 * altMax)).foregroundStyle(.secondary) }
                }
            }
            .chartXAxisLabel("minutes")
            .chartYAxisLabel("score", position: .leading)
            .chartYAxisLabel("altitude", position: .trailing)
            .chartOverlay { proxy in
                GeometryReader { geo in
                    Rectangle().fill(.clear).contentShape(Rectangle())
                        .onTapGesture { loc in
                            guard let plot = proxy.plotFrame else { return }
                            let x = loc.x - geo[plot].origin.x
                            guard let m: Double = proxy.value(atX: x) else { return }
                            if let p = a.points.min(by: { abs($0.min - m) < abs($1.min - m) }) {
                                Task { await store.toggle(p.tag) }
                            }
                        }
                }
            }
            .help("Click a stack to put it in or out")
        } else {
            ContentUnavailableView(store.analysisNote, systemImage: "chart.dots.scatter")
        }
    }
}
