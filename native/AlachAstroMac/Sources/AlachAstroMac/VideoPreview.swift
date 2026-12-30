import AppKit
import SwiftUI

/// A SER/AVI capture as the service describes it (`/api/video/info`): per-frame lists hold one
/// entry per frame; quality, rejected and kept are there once the capture was analysed.
struct VideoInfo: Decodable, Sendable {
    let frames: Int; let width: Int; let height: Int; let bitDepth: Int; let layout: String
    let fps: Double?; let startUtc: String?; let offsetsS: [Double]?
    let timesNote: String; let timesUncertain: Bool
    let crop: Int?
    let quality: [Double?]?; let rejected: [String?]?; let kept: [Bool]?
}

/// Slides through the frames of one capture (Stack tab, "All frames"). One frame is asked for at a
/// time: while the slider moves, the newest position wins and the ones between are skipped.
@MainActor @Observable
final class VideoPreview {
    let service: DerotService
    let camera = StageCamera()
    private(set) var path: String?
    private(set) var info: VideoInfo?
    private(set) var image: NSImage?
    private(set) var imageSize: CGSize = .zero
    /// The frame asked for (slider) and the frame on the stage.
    private(set) var index = 0
    private(set) var shown: Int?
    private(set) var loading = false
    private(set) var playing = false
    private(set) var error: String?
    /// Keep the planet in the middle (needs the analysis, which found it in every frame).
    private(set) var centred = true

    @ObservationIgnored private var pump: Task<Void, Never>?
    @ObservationIgnored private var player: Task<Void, Never>?
    @ObservationIgnored private var generation = 0

    init(service: DerotService) { self.service = service }

    var count: Int { info?.frames ?? 0 }
    var canCentre: Bool { info?.crop != nil }

    /// Open a capture, or read it again (after Analyse) keeping the frame. nil closes.
    func open(_ p: String?) async {
        pause()
        generation += 1
        let gen = generation
        pump?.cancel(); pump = nil
        if p != path { path = p; info = nil; image = nil; index = 0 }
        shown = nil
        error = nil
        guard let p else { loading = false; return }
        loading = true
        do {
            let i: VideoInfo = try await service.getJSON("api/video/info", ["path": p])
            guard gen == generation else { return }
            info = i
            index = min(index, max(i.frames - 1, 0))
            loading = false
            if i.frames == 0 { error = "This capture holds no frames." } else { request() }
        } catch {
            guard gen == generation else { return }
            loading = false
            self.error = error.localizedDescription
        }
    }

    func show(_ i: Int) {
        guard count > 0 else { return }
        index = min(max(i, 0), count - 1)
        request()
    }

    /// Arrows: one frame (or `n`) on or back; stops playing.
    func step(_ n: Int) { pause(); show(index + n) }

    func setCentred(_ on: Bool) { centred = on; shown = nil; request() }

    private func request() {
        guard pump == nil, shown != index, let p = path else { return }
        let gen = generation
        pump = Task {
            while !Task.isCancelled, gen == generation, shown != index {
                let i = index, c = centred && canCentre
                do {
                    let data = try await service.getData("api/video/frame", ["path": p, "index": String(i), "centre": c ? "1" : "0"])
                    guard gen == generation else { return }
                    guard let img = NSImage(data: data), let rep = img.representations.first else { throw URLError(.cannotDecodeContentData) }
                    guard c == (centred && canCentre) else { continue }  // switched meanwhile
                    let size = CGSize(width: rep.pixelsWide, height: rep.pixelsHigh)
                    image = img
                    if size != imageSize || camera.imageSize != size {   // else the zoom and place stay
                        imageSize = size
                        camera.imageSize = size
                        camera.show(CGRect(origin: .zero, size: size))
                    }
                    shown = i
                    error = nil
                } catch {
                    guard gen == generation else { return }
                    self.error = error.localizedDescription
                    pause()
                    break
                }
            }
            if gen == generation { pump = nil }
        }
    }

    // MARK: playing

    static let playRate = 25.0

    func togglePlay() { if playing { pause() } else { play() } }

    func pause() { player?.cancel(); player = nil; playing = false }

    /// Real time at up to 25 pictures a second (frames between are skipped), from the start again
    /// at the end. A slow disk plays slower rather than jumping.
    private func play() {
        guard count > 1 else { return }
        if index >= count - 1 { show(0) }
        playing = true
        let fps = info?.fps ?? Self.playRate
        let stride = max(1, Int((fps / Self.playRate).rounded()))
        let wait = Duration.seconds(Double(stride) / max(fps, 1))
        player = Task {
            while !Task.isCancelled {
                try? await Task.sleep(for: wait)
                if Task.isCancelled { return }
                if shown != index { continue }
                if index >= count - 1 { pause(); return }
                show(index + stride)
            }
        }
    }

    // MARK: what the shown frame is

    private static let isoParser: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss.SSS"
        return f
    }()
    private static let clock: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "UTC")
        f.dateFormat = "HH:mm:ss.SSS"
        return f
    }()

    /// "20:10:03.120 UT" ("≈" when only the file name dates the capture), nil without times.
    var timeText: String? {
        guard let info, let s = info.startUtc, let o = info.offsetsS, index < o.count,
              let d = Self.isoParser.date(from: s) else { return nil }
        return (info.timesUncertain ? "≈ " : "") + Self.clock.string(from: d.addingTimeInterval(o[index])) + " UT"
    }

    /// "Quality 87, kept", or why the frame was rejected; nil before Analyse.
    var verdict: String? {
        guard let info else { return nil }
        if let r = info.rejected, index < r.count, let why = r[index] { return "Rejected: \(why)" }
        guard let q = info.quality, index < q.count, let v = q[index] else { return nil }
        let kept = info.kept.map { index < $0.count && $0[index] } ?? false
        return "Quality \(Int(v.rounded()))" + (kept ? ", kept" : "")
    }
    var isRejected: Bool {
        guard let r = info?.rejected, index < r.count else { return false }
        return r[index] != nil
    }

    /// ← → one frame, ⇧ ten, Space plays.
    var handlers: StageHandlers {
        var h = StageHandlers()
        h.key = { [weak self] e in
            guard let self, self.count > 0 else { return false }
            let n = e.modifierFlags.contains(.shift) ? 10 : 1
            switch e.keyCode {
            case 123: self.step(-n); return true
            case 124: self.step(n); return true
            case 49: if !e.isARepeat { self.togglePlay() }; return true
            default: return false
            }
        }
        return h
    }
}

/// Under the stage: play, step, the slider, and what the frame is.
struct FrameBar: View {
    let video: VideoPreview

    var body: some View {
        VStack(spacing: 6) {
            HStack(spacing: 10) {
                Button { video.togglePlay() } label: {
                    Label(video.playing ? "Pause" : "Play", systemImage: video.playing ? "pause.fill" : "play.fill").frame(width: 16)
                }
                .hint(video.playing ? "Pause (Space)" : "Play (Space)", "Plays the capture in real time.")
                Button { video.step(-1) } label: { Label("Previous frame", systemImage: "chevron.left") }
                    .hint("Previous frame (←)", "⇧← goes ten frames back.")
                    .disabled(video.index <= 0)
                Button { video.step(1) } label: { Label("Next frame", systemImage: "chevron.right") }
                    .hint("Next frame (→)", "⇧→ goes ten frames on.")
                    .disabled(video.index >= video.count - 1)
                SteppedSlider(value: Binding(get: { Double(video.index) }, set: { video.pause(); video.show(Int($0)) }),
                              range: 0...Double(max(video.count - 1, 1)), step: 1)
                    .accessibilityLabel("Frame")
                    .accessibilityValue("\(video.index + 1) of \(video.count)")
            }
            .labelStyle(.iconOnly)
            .buttonStyle(.borderless)
            .disabled(video.count < 2)
            HStack(spacing: 14) {
                Text("Frame \((video.index + 1).formatted()) of \(video.count.formatted())")
                if let t = video.timeText { Text(t).hint(video.info?.timesNote ?? "") }
                if let v = video.verdict { Text(v).foregroundStyle(video.isRejected ? Theme.run : Theme.ink) }
                else if video.info != nil, video.info?.quality == nil { Text("Analyse grades every frame") }
                Spacer(minLength: 8)
                if video.canCentre {
                    Toggle("Centre the planet", isOn: Binding(get: { video.centred }, set: { video.setCentred($0) }))
                        .toggleStyle(.checkbox)
                        .hint("Centre the planet", "Shows the crop that is stacked. Off: the whole frame, as it was captured.")
                }
            }
            .font(.callout).foregroundStyle(.secondary).monospacedDigit().lineLimit(1)
        }
        .opacity(video.count > 0 ? 1 : 0)
        .padding(.horizontal, 16).padding(.vertical, 10)
    }
}
