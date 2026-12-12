import SwiftUI

/// ADC setup helper (docs/design/adc.md): the Capture tab's camera feeds Bayer frames to the service,
/// which measures where blue sits relative to red, splits it into the ADC's rotation and prism errors,
/// and says which way to turn. The simulated camera carries a hidden ADC for practice and the self-test.

struct AdcVec: Codable, Equatable, Sendable { var x: Double; var y: Double; var px: Double?; var arcsec: Double? }

struct AdcAdvice: Codable, Equatable, Sendable {
    var phase: String
    var text: String?
    var rotate: String?
    var separate: String?
    var alongPx: Double?
    var acrossPx: Double?
    var residualPx: Double?
    var tolerancePx: Double?
    var correctionPct: Double?
    var axisErrorDeg: Double?
}

struct AdcPredictRow: Codable, Equatable, Sendable {
    var time: String
    var altitudeDeg: Double
    var dispersionArcsec: Double?
    var dispersionPx: Double?
}

struct AdcPrediction: Codable, Equatable, Sendable {
    var planet: String
    var site: Bool
    var text: String?
    var now: AdcPredictRow?
    var night: [AdcPredictRow]?
}

struct AdcLever: Codable, Equatable, Sendable { var lever: Double; var from: String; var settings: Int }
struct AdcSaved: Codable, Equatable, Sendable { var lever: Double?; var residualPx: Double?; var altitudeDeg: Double?; var practice: Bool? }

struct AdcState: Codable, Equatable, Sendable {
    var open: Bool
    var planet: String?
    var frames: Int?
    var readings: Int?
    var current: AdcVec?
    var trail: [AdcVec]?
    var scatterPx: Double?
    var baseline: AdcVec?
    var cwLearned: Bool?
    var turns: Int?
    var advice: AdcAdvice?
    var arcsecPerPx: Double?
    var prediction: AdcPrediction?
    var suggestedLever: AdcLever?
    var saved: AdcSaved?

    static func decode(_ d: Data) -> AdcState? {
        let j = JSONDecoder()
        j.keyDecodingStrategy = .convertFromSnakeCase
        return try? j.decode(AdcState.self, from: d)
    }
}

@MainActor @Observable
final class AdcStore {
    let service: DerotService
    @ObservationIgnored weak var capture: CaptureStore?
    @ObservationIgnored weak var equipment: EquipmentStore?
    var state: AdcState?
    var prediction: AdcPrediction?
    var error: String?
    var lever = ""
    var starting = false
    /// Seconds between frames sent to the service.
    var interval = 0.2

    init(service: DerotService) { self.service = service }

    var isOpen: Bool { state?.open == true }
    var sim: SimCamera? { capture?.controller?.device as? SimCamera }

    @ObservationIgnored private var predictionKey: (key: String, at: Date)?

    func loadPrediction(force: Bool = false) async {
        guard let capture else { return }
        let key = capture.target.lowercased() + "|" + (equipment?.active ?? "")
        if !force, prediction != nil, let k = predictionKey, k.key == key, Date().timeIntervalSince(k.at) < 300 { return }
        predictionKey = (key, Date())
        prediction = try? await service.getJSON("api/adc/predict", ["planet": capture.target.lowercased(),
                                                                     "setup": equipment?.active ?? ""])
    }

    /// Opens the camera (if needed), starts a session for the Capture tab's target and sends frames.
    func open(seed: UInt64? = nil) async {
        guard let capture, !starting else { return }
        starting = true; defer { starting = false }
        await capture.acquire("adc")
        guard capture.isRunning, let info = capture.info else { error = capture.error ?? "The camera did not open"; return }
        guard info.bayer != nil else {
            error = "The ADC helper needs a colour camera (it compares red and blue)."
            await capture.release("adc"); return
        }
        do {
            let d = try await service.postData("api/adc/open", ["planet": .string(capture.target.lowercased()),
                                                               "setup": .string(equipment?.active ?? "")])
            state = AdcState.decode(d)
        } catch { self.error = error.localizedDescription; await capture.release("adc"); return }
        sim?.simulateADC(seed: seed ?? UInt64.random(in: 1...UInt64.max))
        let service = self.service, gate = PushGate()
        capture.setTap("adc", interval) { [weak self] frame in
            guard let m = mosaicFrame(frame), gate.enter() else { return }
            Task {
                defer { gate.leave() }
                guard let d = try? await service.postData("api/adc/push", [
                    "width": .number(Double(m.width)), "height": .number(Double(m.height)), "step": .number(Double(m.step)),
                    "bayer": .string(frame.bayer ?? "RGGB"), "data": .string(m.data.base64EncodedString())]),
                      let st = AdcState.decode(d) else { return }
                await MainActor.run { if self?.isOpen == true { self?.state = st } }
            }
        }
        error = nil
    }

    func close() async {
        capture?.setTap("adc", 0, nil)
        sim?.simulateADC(seed: nil)
        _ = try? await service.postData("api/adc/close", [:])
        state = nil
        await capture?.release("adc")
    }

    private func post(_ path: String, _ body: [String: JSONValue] = [:]) async {
        do {
            let d = try await service.postData("api/adc/\(path)", body)
            if let st = AdcState.decode(d) { state = st }
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func baseline() async { await post("baseline") }
    func turned(_ dir: String) async { await post("turned", ["direction": .string(dir)]) }
    func reset() async { await post("reset") }
    func save() async {
        let v = Double(lever.replacingOccurrences(of: ",", with: "."))
        var body: [String: JSONValue] = ["practice": .bool(sim != nil)]
        if let v { body["lever"] = .number(v) }
        await post("save", body)
    }
}

// MARK: - views

/// The meter: where blue sits relative to red (px), its recent trail, the atmosphere's axis from the
/// baseline and the "done" circle.
struct AdcMeter: View {
    let state: AdcState

    var body: some View {
        Canvas { ctx, size in
            let side = min(size.width, size.height)
            let c = CGPoint(x: size.width / 2, y: size.height / 2)
            let base = state.baseline.map { hypot($0.x, $0.y) } ?? 0
            let cur = state.current.map { hypot($0.x, $0.y) } ?? 0
            let span = max(3, base * 1.25, cur * 1.15)
            let k = side / 2 * 0.92 / span
            func pt(_ x: Double, _ y: Double) -> CGPoint { CGPoint(x: c.x + x * k, y: c.y + y * k) }
            // rings every px (or every 2 px when far out)
            let stepPx = span > 8 ? 2.0 : 1.0
            var r = stepPx
            while r <= span {
                ctx.stroke(Path(ellipseIn: CGRect(x: c.x - r * k, y: c.y - r * k, width: 2 * r * k, height: 2 * r * k)),
                           with: .color(Theme.muted.opacity(0.18)), lineWidth: 0.6)
                r += stepPx
            }
            var cross = Path()
            cross.move(to: CGPoint(x: c.x - side / 2, y: c.y)); cross.addLine(to: CGPoint(x: c.x + side / 2, y: c.y))
            cross.move(to: CGPoint(x: c.x, y: c.y - side / 2)); cross.addLine(to: CGPoint(x: c.x, y: c.y + side / 2))
            ctx.stroke(cross, with: .color(Theme.muted.opacity(0.25)), lineWidth: 0.6)
            if let tol = state.advice?.tolerancePx {
                let rr = tol * k
                ctx.fill(Path(ellipseIn: CGRect(x: c.x - rr, y: c.y - rr, width: 2 * rr, height: 2 * rr)),
                         with: .color(Theme.ink.opacity(0.10)))
            }
            if let b = state.baseline {   // the atmosphere's axis (toward the zenith) and its size
                var axis = Path()
                axis.move(to: pt(-b.x * 1.2, -b.y * 1.2)); axis.addLine(to: pt(b.x * 1.2, b.y * 1.2))
                ctx.stroke(axis, with: .color(Theme.run.opacity(0.5)), style: StrokeStyle(lineWidth: 1, dash: [4, 4]))
                let p = pt(b.x, b.y)
                ctx.stroke(Path(ellipseIn: CGRect(x: p.x - 5, y: p.y - 5, width: 10, height: 10)), with: .color(Theme.run), lineWidth: 1.2)
            }
            let trail = state.trail ?? []
            for (i, v) in trail.enumerated() {
                let p = pt(v.x, v.y), a = 0.15 + 0.5 * Double(i + 1) / Double(max(trail.count, 1))
                ctx.fill(Path(ellipseIn: CGRect(x: p.x - 2, y: p.y - 2, width: 4, height: 4)), with: .color(Color(hex: 0x4F8BFF).opacity(a)))
            }
            if let v = state.current {
                let done = state.advice?.phase == "done"
                let col = done ? Theme.ink : Color(hex: 0x4F8BFF)
                let p = pt(v.x, v.y)
                var arrow = Path(); arrow.move(to: c); arrow.addLine(to: p)
                ctx.stroke(arrow, with: .color(col), style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
                let ang = atan2(p.y - c.y, p.x - c.x)
                if hypot(p.x - c.x, p.y - c.y) > 8 {
                    var head = Path()
                    head.move(to: p)
                    head.addLine(to: CGPoint(x: p.x - 9 * cos(ang - 0.45), y: p.y - 9 * sin(ang - 0.45)))
                    head.move(to: p)
                    head.addLine(to: CGPoint(x: p.x - 9 * cos(ang + 0.45), y: p.y - 9 * sin(ang + 0.45)))
                    ctx.stroke(head, with: .color(col), style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
                }
                ctx.fill(Path(ellipseIn: CGRect(x: c.x - 3, y: c.y - 3, width: 6, height: 6)), with: .color(.red.opacity(0.8)))
            }
        }
        .aspectRatio(1, contentMode: .fit)
        .hint("Where blue sits relative to red (px, as on screen). Red dot = red image; arrow = blue. Amber: the atmosphere's spread from the baseline. Grey disc: close enough")
    }
}

/// The strip under the stage while the ADC helper runs: meter, numbers and the next step.
struct AdcPanel: View {
    @Environment(AdcStore.self) private var adc

    var body: some View {
        HStack(alignment: .top, spacing: 18) {
            if let st = adc.state { AdcMeter(state: st).frame(width: 170, height: 170) }
            VStack(alignment: .leading, spacing: 6) {
                let st = adc.state, a = st?.advice
                HStack(spacing: 10) {
                    Text("ADC").font(.caption.weight(.semibold))
                    if let v = st?.current, let px = v.px {
                        Text(String(format: "red–blue %.1f px", px) + (v.arcsec.map { String(format: " · %.2f″", $0) } ?? ""))
                            .font(.callout.monospacedDigit().weight(.semibold))
                    }
                    if let s = st?.scatterPx { Text(String(format: "± %.1f", s)).font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
                }
                if let line = baselineLine(st) {
                    Text(line).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
                if let t = a?.text {
                    Label(t, systemImage: icon(a?.phase))
                        .font(.callout)
                        .foregroundStyle(a?.phase == "done" ? Theme.ink : a?.phase == "no-planet" ? Theme.run : .primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                AdcButtons()
            }
            Spacer(minLength: 0)
        }
    }

    private func baselineLine(_ st: AdcState?) -> String? {
        let a = st?.advice
        if let b = st?.baseline, let px = b.px {
            var t = String(format: "Atmosphere (baseline) %.1f px", px)
            if let s = b.arcsec { t += String(format: " · %.2f″", s) }
            if let c = a?.correctionPct { t += String(format: " · ADC corrects %.0f %%", c) }
            if let e = a?.axisErrorDeg { t += String(format: " · axis %+.0f°", e) }
            return t
        }
        if let p = st?.prediction?.now, let d = p.dispersionPx {
            return String(format: "Predicted at %.0f°: %.1f px", p.altitudeDeg, d)
        }
        return nil
    }

    private func icon(_ phase: String?) -> String {
        switch phase {
        case "done": "checkmark.circle.fill"
        case "rotate": "arrow.triangle.2.circlepath"
        case "open", "separate": "arrow.left.and.right"
        case "baseline": "scope"
        case "no-planet": "exclamationmark.triangle"
        default: "hourglass"
        }
    }
}

struct AdcButtons: View {
    @Environment(AdcStore.self) private var adc

    var body: some View {
        let a = adc.state?.advice
        HStack(spacing: 8) {
            if adc.state?.baseline == nil {
                Button("Record baseline") { Task { await adc.baseline() } }
                    .buttonStyle(.glassProminent).alachTint()
                    .disabled(adc.state?.current == nil)
                    .hint("The ADC is at no correction now: remember the atmosphere's own spread and direction")
            } else {
                Button { Task { await adc.turned("cw") } } label: { Label("Turned clockwise", systemImage: "arrow.clockwise") }
                    .buttonStyle(a?.rotate == "cw" ? AnyPrimitiveButtonStyle(.glassProminent) : AnyPrimitiveButtonStyle(.glass))
                    .hint("You turned the ADC body clockwise (seen from behind the camera)")
                Button { Task { await adc.turned("ccw") } } label: { Label("Turned counter-clockwise", systemImage: "arrow.counterclockwise") }
                    .buttonStyle(a?.rotate == "ccw" ? AnyPrimitiveButtonStyle(.glassProminent) : AnyPrimitiveButtonStyle(.glass))
                    .hint("You turned the ADC body counter-clockwise (seen from behind the camera)")
            }
            Button("Start over") { Task { await adc.reset() } }.buttonStyle(.glass).tint(nil)
        }
        .controlSize(.small)
    }
}

/// Type-erased button style so a button can switch between prominent and plain glass.
struct AnyPrimitiveButtonStyle: PrimitiveButtonStyle {
    private let make: (Configuration) -> AnyView
    init<S: PrimitiveButtonStyle>(_ s: S) { make = { AnyView(s.makeBody(configuration: $0)) } }
    func makeBody(configuration: Configuration) -> some View { make(configuration) }
}

/// Inspector section: prediction, start/stop, lever log, and practice controls on the simulator.
struct AdcSection: View {
    @Environment(AdcStore.self) private var adc
    @Environment(CaptureStore.self) private var capture

    var body: some View {
        @Bindable var adc = adc
        Section("ADC") {
            let p = adc.state?.prediction ?? adc.prediction
            if let t = p?.text { Text(t).font(.caption).foregroundStyle(.secondary) }
            if let night = p?.night?.filter({ $0.altitudeDeg > 5 }), night.count > 1 {
                AdcNightStrip(rows: night)
            }
            if adc.isOpen {
                if let s = adc.state?.suggestedLever {
                    Text(String(format: "Your lever for this altitude: about %.1f (%@)", s.lever, s.from))
                        .font(.caption).foregroundStyle(.secondary)
                }
                LabeledContent("Lever") {
                    HStack {
                        TextField("optional", text: $adc.lever).labelsHidden().frame(width: 70).multilineTextAlignment(.trailing)
                        Button("Save setting") { Task { await adc.save() } }.controlSize(.small)
                    }
                }
                .hint("The lever / scale value your ADC shows now (optional). Saved with the altitude, so next time the helper suggests it")
                if let s = adc.state?.saved {
                    Text((s.practice == true ? "Practice (not logged)" : "Saved") + (s.lever.map { String(format: ": lever %.1f", $0) } ?? "")
                         + (s.altitudeDeg.map { String(format: " at %.0f°", $0) } ?? ""))
                        .font(.caption).foregroundStyle(.secondary)
                }
                if let sim = adc.sim {
                    LabeledContent("Simulated ADC") {
                        HStack(spacing: 4) {
                            Button { sim.turnADC(degrees: 5) } label: { Image(systemName: "arrow.clockwise").accessibilityLabel("Turn clockwise 5 degrees") }.hint("Turn the practice ADC clockwise 5°")
                            Button { sim.turnADC(degrees: -5) } label: { Image(systemName: "arrow.counterclockwise").accessibilityLabel("Turn counter-clockwise 5 degrees") }.hint("Turn it counter-clockwise 5°")
                            Button { sim.moveADCLever(-0.05) } label: { Image(systemName: "minus").accessibilityLabel("Close the prisms") }.hint("Close the prisms a little")
                            Button { sim.moveADCLever(0.05) } label: { Image(systemName: "plus").accessibilityLabel("Open the prisms") }.hint("Open the prisms a little")
                        }
                        .controlSize(.small)
                    }
                }
                Button("Close ADC helper") { Task { await adc.close() } }
            } else {
                Button(adc.starting ? "Starting…" : "Set up the ADC", systemImage: "rainbow") { Task { await adc.open() } }
                    .disabled(adc.starting || capture.selectedID == nil || capture.isRecording)
                    .hint("Measure the red–blue fringe live and get step-by-step advice to rotate and open the ADC")
            }
        }
        .task(id: capture.target) { await adc.loadPrediction() }
    }
}

/// Dispersion over the next hours: one bar per half hour (height = px).
struct AdcNightStrip: View {
    let rows: [AdcPredictRow]

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Canvas { ctx, size in
                let vals = rows.map { $0.dispersionPx ?? $0.dispersionArcsec ?? 0 }
                let hi = max(vals.max() ?? 1, 1)
                let w = size.width / CGFloat(rows.count)
                for (i, v) in vals.enumerated() {
                    let h = size.height * CGFloat(min(v / hi, 1))
                    let r = CGRect(x: CGFloat(i) * w + 1, y: size.height - h, width: max(w - 2, 1), height: h)
                    ctx.fill(Path(roundedRect: r, cornerRadius: 1.5), with: .color((v >= 1 ? Theme.run : Theme.ink.opacity(0.5)).opacity(0.7)))
                }
            }
            .frame(height: 34)
            HStack {
                Text(String(rows.first?.time.dropFirst(11).prefix(5) ?? "") + " UT")
                Spacer()
                Text(String(rows.last?.time.dropFirst(11).prefix(5) ?? "") + " UT")
            }
            .font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
        }
        .hint("Red–blue spread over the coming hours while the planet is above 5° (amber: a pixel or more, where an ADC helps)")
    }
}
