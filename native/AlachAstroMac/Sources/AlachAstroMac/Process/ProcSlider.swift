import AppKit
import SwiftUI

/// One slider per control part, with a unique identity (nested ForEach ids would collide).
struct ProcRow { let id: String; let key: ProcKey; let label: String; let control: ProcControl }

@MainActor func rows(_ step: ProcStep) -> [ProcRow] {
    step.controls.flatMap { c in
        (0..<c.parts).map { part in
            let key = ProcKey(step: step.key, field: c.field, index: c.index, part: part)
            return ProcRow(id: "\(step.key).\(c.field).\(c.index ?? -1).\(part)", key: key,
                           label: c.parts > 1 ? c.label.replacingOccurrences(of: "x/y", with: part == 0 ? "x" : "y") : c.label,
                           control: c)
        }
    }
}

/// One control in one row: name, slider, exact value, reset to the Auto default.
struct ProcSlider: View {
    @Environment(ProcessStore.self) private var store
    let key: ProcKey
    let label: String
    let control: ProcControl

    var body: some View {
        let v = store.value(key)
        let d = store.defaultValue(key)
        HStack(spacing: 10) {
            Text(label).font(.callout).lineLimit(1).truncationMode(.tail)
                .frame(width: 112, alignment: .leading)
            ValueSlider(value: v, range: control.min...control.max, step: control.step, mark: d) { x, editing in
                store.edit(key, x, dragging: editing)   // scaled preview while dragging, full on release
            }
            TextField(label, value: Binding(get: { store.value(key) }, set: { store.edit(key, min(max($0, control.min), control.max), dragging: false) }),
                      format: .number.precision(.fractionLength(control.decimals)))
                .labelsHidden().textFieldStyle(.plain)
                .frame(width: 46).multilineTextAlignment(.trailing).monospacedDigit()
                .font(.callout)
            Button { store.reset(key) } label: { Image(systemName: "arrow.counterclockwise").font(.caption).accessibilityLabel("Reset") }
                .buttonStyle(.borderless)
                .opacity(d == nil || d == v ? 0.25 : 1)
                .disabled(d == nil || d == v)
                .help(d.map { "Reset to \(String(format: "%.\(control.decimals)f", $0))" } ?? "Reset")
        }
        .help(control.hint.isEmpty ? label : "\(label): \(control.hint)")
    }
}

/// A slim slider: thin track, fill from zero (signed ranges) or from the start, a tick at the
/// Auto/default value, a round knob. Drag or click to set; double-click jumps to the tick.
struct ValueSlider: View {
    let value: Double
    let range: ClosedRange<Double>
    var step: Double = 0
    var mark: Double?
    let onChange: (Double, Bool) -> Void
    @Environment(\.isEnabled) private var enabled
    private let knob: CGFloat = 14

    private func frac(_ x: Double) -> Double {
        let span = range.upperBound - range.lowerBound
        return span > 0 ? min(max((x - range.lowerBound) / span, 0), 1) : 0
    }
    private func snap(_ x: Double) -> Double {
        let c = min(max(x, range.lowerBound), range.upperBound)
        guard step > 0 else { return c }
        return min(max((c - range.lowerBound) / step, 0).rounded() * step + range.lowerBound, range.upperBound)
    }

    var body: some View {
        GeometryReader { g in
            let w = max(g.size.width - knob, 1)
            let pos = { (x: Double) in CGFloat(frac(x)) * w + knob / 2 }
            let origin = range.lowerBound < 0 && range.upperBound > 0 ? 0.0 : range.lowerBound
            let a = min(pos(origin), pos(value)), b = max(pos(origin), pos(value))
            ZStack(alignment: .leading) {
                Capsule().fill(Color.primary.opacity(0.12))
                    .frame(width: w, height: 4).offset(x: knob / 2)
                Capsule().fill(enabled ? Theme.control : Color.secondary.opacity(0.6))
                    .frame(width: max(b - a, 0), height: 4).offset(x: a)
                if let m = mark {
                    Capsule().fill(Color.primary.opacity(0.45))
                        .frame(width: 2, height: 10).offset(x: pos(m) - 1)
                }
                Circle().fill(.white)
                    .overlay(Circle().strokeBorder(Color.black.opacity(0.15), lineWidth: 0.5))
                    .shadow(color: .black.opacity(0.35), radius: 1.5, y: 0.5)
                    .frame(width: knob, height: knob)
                    .offset(x: pos(value) - knob / 2)
            }
            .frame(height: g.size.height)
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { e in
                        onChange(snap(range.lowerBound + Double((e.location.x - knob / 2) / w) * (range.upperBound - range.lowerBound)), true)
                    }
                    .onEnded { e in
                        onChange(snap(range.lowerBound + Double((e.location.x - knob / 2) / w) * (range.upperBound - range.lowerBound)), false)
                    }
            )
            .simultaneousGesture(TapGesture(count: 2).onEnded { if let m = mark { onChange(m, false) } })
        }
        .frame(height: 20)
        .accessibilityElement()
        .accessibilityValue(Text(String(format: "%g", value)))
        .accessibilityAdjustableAction { dir in
            let s = step > 0 ? step : (range.upperBound - range.lowerBound) / 100
            onChange(snap(value + (dir == .increment ? s : -s)), false)
        }
    }
}
