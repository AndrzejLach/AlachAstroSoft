import AppKit
import Charts
import ScreenCaptureKit
import SwiftUI

struct CollimateSidebar: View {
    @Environment(CollimateStore.self) private var store

    var body: some View {
        List {
            if let s = store.state, !s.source.isEmpty {
                Section("Source") {
                    Label(s.source == "simulator" ? "Simulator (hidden rig)"
                          : s.source == "stream" ? (store.usingCamera ? (store.capture?.info?.name ?? "Camera") : (store.liveWindow?.label ?? "Live window"))
                          : (s.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""),
                          systemImage: s.source == "simulator" ? "cube.transparent" : s.source == "stream" ? "macwindow" : "folder")
                        .lineLimit(2)
                    LabeledContent("Frames") { Text("\(s.seq)").monospacedDigit() }
                    if s.source == "folder" { LabeledContent("Files") { Text("\(s.files)").monospacedDigit() } }
                    if !s.frameName.isEmpty { Text(s.frameName).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle) }
                    if !s.running { Text("Stopped").font(.caption).foregroundStyle(.secondary) }
                    ForEach(s.errors, id: \.self) { Text($0).font(.caption).foregroundStyle(Theme.run) }
                }
                Section("Steps") {
                    ForEach(Array(s.segments.enumerated().reversed()), id: \.offset) { i, seg in
                        StepRow(index: i, seg: seg)
                    }
                }
            }
        }
    }
}

struct StepRow: View {
    let index: Int
    let seg: CollSegment

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(index == 0 ? "Start" : seg.kind.capitalized).font(.callout.weight(.medium))
                Spacer()
                if let a = seg.average {
                    Text(String(format: "%.1f %%", a.magnitude * 100)).monospacedDigit().font(.callout)
                }
            }
            HStack(spacing: 8) {
                ForEach(0..<3, id: \.self) { i in
                    let t = i < seg.turns.count ? seg.turns[i] : 0
                    if t != 0 {
                        Text("\(["A", "B", "C"][i]) \(t > 0 ? "↻" : "↺") \(turnText(t))")
                            .foregroundStyle(TurnColor.of(t)).font(.caption.monospacedDigit())
                    }
                }
                Spacer()
                Text("\(seg.good) frames").font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }
}

func turnText(_ t: Double) -> String {
    let n = Int((abs(t) * 16).rounded())
    return n > 0 && abs(abs(t) * 16 - Double(n)) < 0.05 ? sixteenthsText(n) : String(format: "%.0f°", abs(t) * 360)
}
