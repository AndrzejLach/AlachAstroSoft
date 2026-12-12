import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

struct ConvergenceChart: View {
    let points: [CollPoint]
    let tolerance: Double
    let marks: [Double]

    var body: some View {
        let t0 = points.first?.t ?? 0
        VStack(alignment: .leading, spacing: 4) {
            Text("Offset over time").font(.caption.weight(.semibold))
            Chart {
                ForEach(Array(points.enumerated()), id: \.offset) { _, p in
                    PointMark(x: .value("s", p.t - t0), y: .value("Offset %", p.m * 100))
                        .symbolSize(10).foregroundStyle(Theme.astro.opacity(0.7))
                }
                ForEach(marks.filter { $0 >= t0 }, id: \.self) { m in
                    RuleMark(x: .value("turn", m - t0)).foregroundStyle(Theme.run.opacity(0.6))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
                RuleMark(y: .value("tolerance", tolerance * 100)).foregroundStyle(Theme.astro)
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [5, 3]))
            }
            .chartXAxisLabel("seconds")
            .chartYAxisLabel("offset %")
        }
        .help("Every frame's offset; dashed orange lines = recorded turns, teal line = tolerance")
    }
}
