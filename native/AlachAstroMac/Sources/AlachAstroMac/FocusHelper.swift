import AVFoundation
import Charts
import SwiftUI

// Phase 10b: focus helper. A live "is it getting sharper?" meter over the Capture tab's camera.
// Single frames swing with the seeing, so the meter reads the lucky moments: the best 10 % of the
// last ~2.5 s. Planets use the capture loop's detail measure (Laplacian RMS / disc brightness,
// higher = sharper); a star uses its half-flux diameter (smaller = sharper). A focus run records
// that peak at each focuser step and fits a parabola to say where the best focus was.

/// Half-flux diameter of a star around (cx, cy) in a grey image (background subtracted), px.
func halfFluxDiameter(_ img: [Float], width w: Int, height h: Int, cx: Double, cy: Double,
                      radius: Double, background: Float) -> Double? {
    let r = Int(radius.rounded(.up))
    let x0 = max(0, Int(cx) - r), x1 = min(w - 1, Int(cx) + r)
    let y0 = max(0, Int(cy) - r), y1 = min(h - 1, Int(cy) + r)
    guard x1 > x0, y1 > y0 else { return nil }
    var pts: [(d: Double, f: Double)] = []
    var total = 0.0, sx = 0.0, sy = 0.0
    for y in y0...y1 {
        for x in x0...x1 {
            let f = Double(max(0, img[y * w + x] - background))
            sx += f * Double(x); sy += f * Double(y); total += f
        }
    }
    guard total > 0 else { return nil }
    let mx = sx / total, my = sy / total   // centroid: the target's centre is only approximate
    for y in y0...y1 {
        for x in x0...x1 {
            let d = hypot(Double(x) - mx, Double(y) - my)
            if d <= radius { pts.append((d, Double(max(0, img[y * w + x] - background)))) }
        }
    }
    let sum = pts.reduce(0) { $0 + $1.f }
    guard sum > 0 else { return nil }
    pts.sort { $0.d < $1.d }
    var acc = 0.0
    for p in pts {
        acc += p.f
        if acc >= sum / 2 { return max(1, 2 * p.d) }
    }
    return nil
}

/// The fitted best focus of a run: a parabola through the peak and its neighbours.
struct FocusFit: Equatable {
    let best: Double        // step number (fractional)
    let value: Double       // metric there
    let fitted: Bool        // false when the curve has no turning point yet (keep going)
}

func fitFocus(_ points: [(x: Double, y: Double)], higherIsBetter: Bool) -> FocusFit? {
    guard points.count >= 3 else { return nil }
    let s = points.sorted { $0.x < $1.x }
    let k = higherIsBetter ? s.indices.max { s[$0].y < s[$1].y }! : s.indices.min { s[$0].y < s[$1].y }!
    let lo = max(0, k - 2), hi = min(s.count - 1, k + 2)
    guard k > 0, k < s.count - 1, hi - lo >= 2 else { return FocusFit(best: s[k].x, value: s[k].y, fitted: false) }
    // least squares y = a x^2 + b x + c over the window (x centred for conditioning)
    let win = Array(s[lo...hi]), xm = win.map(\.x).reduce(0, +) / Double(win.count)
    var m = [[Double]](repeating: [0, 0, 0, 0], count: 3)
    for p in win {
        let x = p.x - xm, row = [x * x, x, 1.0]
        for i in 0..<3 {
            for j in 0..<3 { m[i][j] += row[i] * row[j] }
            m[i][3] += row[i] * p.y
        }
    }
    for c in 0..<3 {   // Gauss-Jordan
        guard let piv = (c..<3).max(by: { abs(m[$0][c]) < abs(m[$1][c]) }), abs(m[piv][c]) > 1e-12 else {
            return FocusFit(best: s[k].x, value: s[k].y, fitted: false)
        }
        m.swapAt(c, piv)
        for r in 0..<3 where r != c {
            let f = m[r][c] / m[c][c]
            for j in c..<4 { m[r][j] -= f * m[c][j] }
        }
    }
    let a = m[0][3] / m[0][0], b = m[1][3] / m[1][1], cc = m[2][3] / m[2][2]
    guard higherIsBetter ? a < 0 : a > 0 else { return FocusFit(best: s[k].x, value: s[k].y, fitted: false) }
    let v = min(max(-b / (2 * a), win.first!.x - xm), win.last!.x - xm)
    return FocusFit(best: v + xm, value: a * v * v + b * v + cc, fitted: true)
}

@MainActor @Observable
final class FocusMeter {
    struct Sample: Equatable { let t: Date; let v: Double }
    struct Step: Identifiable, Equatable { let id: Int; let position: Double; let value: Double }

    var on = false { didSet { if !on { beeper.stop() } else if beep { beeper.start() } } }
    /// "planet" (detail, higher is better) or "star" (half-flux diameter, lower is better).
    private(set) var mode = "planet"
    private(set) var samples: [Sample] = []
    /// Lucky value now (best 10 % of the window) and the best seen since the reset.
    private(set) var current: Double?
    private(set) var best: Double?
    /// +1 getting better, -1 worse, 0 steady (compared with ~1.5 s ago).
    private(set) var trend = 0
    private(set) var history: [Sample] = []   // lucky value, 4 per second, last 90 s
    private(set) var steps: [Step] = []
    var stepPosition = 0.0
    var stepSize = 1.0
    var beep = false { didSet { beep && on ? beeper.start() : beeper.stop() } }
    let window = 2.5
    private var lastSeen: Date?
    private var lastHistory = Date.distantPast
    private let beeper = FocusBeeper()

    var higherIsBetter: Bool { mode == "planet" }
    var unit: String { mode == "planet" ? "detail" : "HFD px" }
    var fit: FocusFit? { fitFocus(steps.map { ($0.position, $0.value) }, higherIsBetter: higherIsBetter) }
    /// Current value as a share of the best (1 = at the best seen), for the bar and the beep.
    var quality: Double? {
        guard let c = current, let b = best, b > 0, c > 0 else { return nil }
        return higherIsBetter ? c / b : b / c
    }

    func better(_ a: Double, than b: Double) -> Bool { higherIsBetter ? a > b : a < b }

    /// Feeds the capture loop's measures (each preview frame once).
    func add(sharpness: Double?, starHFD: Double?, at t: Date) {
        guard on, t != lastSeen else { return }
        lastSeen = t
        let m = starHFD != nil ? "star" : "planet"
        guard let v = starHFD ?? sharpness, v.isFinite, v > 0 else { return }
        if m != mode { mode = m; reset(keepSteps: false) }
        samples.append(Sample(t: t, v: v))
        samples.removeFirst(samples.prefix { t.timeIntervalSince($0.t) > window }.count)
        guard samples.count >= 5 else { return }
        let sorted = samples.map(\.v).sorted()
        let lucky = higherIsBetter ? sorted[Int(Double(sorted.count - 1) * 0.9)] : sorted[Int(Double(sorted.count - 1) * 0.1)]
        current = lucky
        if best == nil || better(lucky, than: best!) { best = lucky }
        if t.timeIntervalSince(lastHistory) >= 0.25 {
            lastHistory = t
            history.append(Sample(t: t, v: lucky))
            history.removeFirst(history.prefix { t.timeIntervalSince($0.t) > 90 }.count)
            if let old = history.last(where: { t.timeIntervalSince($0.t) >= 1.5 }) {
                let r = lucky / old.v
                trend = r > 1.03 ? (higherIsBetter ? 1 : -1) : r < 0.97 ? (higherIsBetter ? -1 : 1) : 0
            }
        }
        if let q = quality { beeper.level = q }
    }

    /// Records the lucky value at the current focuser position and moves on by one step.
    func recordStep() {
        guard let c = current else { return }
        steps.append(Step(id: steps.count, position: stepPosition, value: c))
        stepPosition += stepSize
    }

    func undoStep() {
        guard let last = steps.popLast() else { return }
        stepPosition = last.position
    }

    func reset(keepSteps: Bool = true) {
        samples = []; history = []; current = nil; best = nil; trend = 0
        if !keepSteps { steps = []; stepPosition = 0 }
    }

    /// One line on what to do with the run so far.
    var advice: String {
        guard steps.count >= 3 else {
            return "Turn the focuser one step, let the number settle, then press Record step. \(3 - steps.count) more to fit a curve."
        }
        guard let f = fit else { return "" }
        guard f.fitted else {
            let edge = f.best == steps.map(\.position).max() ? "still improving: keep going the same way" : "best at the first step: go the other way"
            return "No turning point yet (\(edge))."
        }
        let back = f.best - stepPosition
        return String(format: "Best focus near step %.1f. From here (step %.0f): %@ %.1f step%@.",
                      f.best, stepPosition, back < 0 ? "go back" : "go forward", abs(back), abs(back) >= 1.5 ? "s" : "")
    }
}

/// Short tone blips whose pitch rises with focus quality (focus without looking at the screen).
final class FocusBeeper: @unchecked Sendable {
    private let engine = AVAudioEngine()
    private var node: AVAudioSourceNode?
    private let lock = NSLock()
    private var freq = 440.0, phase = 0.0, t = 0.0
    private var running = false
    var level: Double = 0 { didSet { lock.withLock { freq = 300 + 900 * min(max((level - 0.6) / 0.4, 0), 1) } } }

    func start() {
        guard !running else { return }
        let sr = engine.outputNode.outputFormat(forBus: 0).sampleRate
        let fmt = AVAudioFormat(standardFormatWithSampleRate: sr > 0 ? sr : 44_100, channels: 1)!
        let n = AVAudioSourceNode(format: fmt) { [weak self] _, _, frames, abl -> OSStatus in
            guard let self else { return noErr }
            let buf = UnsafeMutableAudioBufferListPointer(abl)
            let (f, rate) = self.lock.withLock { (self.freq, fmt.sampleRate) }
            for i in 0..<Int(frames) {
                self.t += 1 / rate
                let cycle = self.t.truncatingRemainder(dividingBy: 0.4)
                let on = cycle < 0.08
                self.phase += 2 * .pi * f / rate
                let env = on ? sin(.pi * cycle / 0.08) : 0
                let v = Float(0.18 * env * sin(self.phase))
                for b in buf { b.mData?.assumingMemoryBound(to: Float.self)[i] = v }
            }
            return noErr
        }
        engine.attach(n)
        engine.connect(n, to: engine.mainMixerNode, format: fmt)
        node = n
        do { try engine.start(); running = true } catch { engine.detach(n); node = nil }
    }

    func stop() {
        guard running else { return }
        engine.stop()
        if let n = node { engine.detach(n) }
        node = nil; running = false
    }
}

/// Bottom panel of the Capture tab while the focus helper is on.
struct FocusPanel: View {
    @Environment(CaptureStore.self) private var store

    var body: some View {
        @Bindable var f = store.focus
        HStack(alignment: .top, spacing: 20) {
            VStack(alignment: .leading, spacing: 4) {
                Text(f.mode == "planet" ? "Focus · planet detail" : "Focus · star size (HFD)").font(.caption.weight(.semibold))
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(f.current.map { String(format: f.mode == "planet" ? "%.1f" : "%.2f", $0) } ?? "–")
                        .font(.system(size: 44, weight: .bold, design: .rounded).monospacedDigit())
                    Image(systemName: f.trend > 0 ? "arrow.up.circle.fill" : f.trend < 0 ? "arrow.down.circle.fill" : "equal.circle")
                        .font(.title2)
                        .foregroundStyle(f.trend > 0 ? Theme.ink : f.trend < 0 ? Theme.run : .secondary)
                        .help(f.trend > 0 ? "Getting sharper" : f.trend < 0 ? "Getting softer" : "Steady")
                }
                if let q = f.quality {
                    ProgressView(value: min(q, 1)).tint(q > 0.97 ? Theme.ink : .secondary).frame(width: 170)
                    Text(String(format: "%.0f %% of the best (%@)", min(q, 1) * 100,
                                String(format: f.mode == "planet" ? "%.1f" : "%.2f px", f.best ?? 0)))
                        .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                } else {
                    Text(!store.live.hasTarget ? "No planet or star in view." : "Measuring…").font(.caption).foregroundStyle(.secondary)
                }
                HStack(spacing: 10) {
                    Toggle("Beep", isOn: $f.beep).toggleStyle(.switch).controlSize(.mini)
                        .help("Tone blips that rise in pitch as focus improves")
                    Button("Reset best") { f.reset() }.controlSize(.small)
                }
            }
            .frame(width: 220, alignment: .leading)
            Chart(f.history, id: \.t) { s in
                LineMark(x: .value("t", s.t), y: .value(f.unit, s.v)).foregroundStyle(Theme.ink.opacity(0.85))
                if let b = f.best { RuleMark(y: .value("best", b)).foregroundStyle(.secondary.opacity(0.5)).lineStyle(.init(dash: [3, 3])) }
            }
            .chartXAxis(.hidden)
            .chartYScale(domain: .automatic(includesZero: false))
            .frame(minWidth: 160)
            .help("The lucky value over the last 90 s; dashed line = best so far")
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Text("Focus run").font(.caption.weight(.semibold))
                    Spacer()
                    Text(String(format: "step %.0f", f.stepPosition)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    Button("Record step") { f.recordStep() }.controlSize(.small).disabled(f.current == nil)
                        .keyboardShortcut(.return, modifiers: [])
                    Button("Undo") { f.undoStep() }.controlSize(.small).disabled(f.steps.isEmpty)
                    Button("Clear") { f.reset(keepSteps: false) }.controlSize(.small).disabled(f.steps.isEmpty)
                }
                if f.steps.count >= 2 {
                    Chart {
                        ForEach(f.steps) { s in PointMark(x: .value("step", s.position), y: .value(f.unit, s.value)).foregroundStyle(Theme.ink) }
                        if let fit = f.fit, fit.fitted { RuleMark(x: .value("best", fit.best)).foregroundStyle(Theme.astro.opacity(0.6)) }
                    }
                    .chartYScale(domain: .automatic(includesZero: false))
                    .frame(height: 60)
                }
                Text(f.advice).font(.caption).fixedSize(horizontal: false, vertical: true)
            }
            .frame(width: 300)
        }
    }
}
