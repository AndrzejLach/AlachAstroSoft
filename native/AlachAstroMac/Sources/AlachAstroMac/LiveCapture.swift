import AppKit
import CoreMedia
import ScreenCaptureKit

/// Phase 7b: live frames from another app's window (ASICap's preview) via ScreenCaptureKit.
/// The capture program keeps the camera; we read its preview window a few times a second,
/// turn the chosen region into 8-bit grey and push it to the service (`/api/collimate/push`).

struct CaptureWindow: Identifiable, Hashable, Sendable {
    let id: CGWindowID
    let app: String
    let title: String
    let size: CGSize
    let preferred: Bool
    var label: String { title.isEmpty ? app : "\(app) — \(title)" }
    /// This app's own practice window (SimulatorWindow).
    var isSimulator: Bool { title == SimulatorWindow.title }
}

enum ScreenAccess {
    static var granted: Bool { CGPreflightScreenCaptureAccess() }
    /// Shows the system prompt once; later calls only report.
    @discardableResult static func request() -> Bool { CGRequestScreenCaptureAccess() }
    static func openSettings() {
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") {
            NSWorkspace.shared.open(u)
        }
    }
    /// Capture programs listed first.
    static let preferredApps = ["ASICap", "ASIStudio", "ASIImg", "ASILive", "FireCapture", "SharpCap", "N.I.N.A", "Siril"]
}

/// One grey frame ready to push.
struct GreyFrame: Sendable {
    let data: Data
    let width: Int
    let height: Int
}

/// BGRA pixels -> 8-bit grey of a region (normalised 0...1 rect, nil = all), integer-binned so the
/// longer side is at most `maxSide`.
func greyFrame(base: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int,
               region: CGRect?, maxSide: Int = 900) -> GreyFrame? {
    var x0 = 0, y0 = 0, x1 = width, y1 = height
    if let r = region {
        x0 = max(0, min(width - 1, Int(r.minX * CGFloat(width))))
        y0 = max(0, min(height - 1, Int(r.minY * CGFloat(height))))
        x1 = max(x0 + 1, min(width, Int(r.maxX * CGFloat(width))))
        y1 = max(y0 + 1, min(height, Int(r.maxY * CGFloat(height))))
    }
    let cw = x1 - x0, ch = y1 - y0
    guard cw >= 16, ch >= 16 else { return nil }
    let f = max(1, Int((Double(max(cw, ch)) / Double(maxSide)).rounded(.up)))
    let ow = cw / f, oh = ch / f
    var out = Data(count: ow * oh)
    let px = base.assumingMemoryBound(to: UInt8.self)
    out.withUnsafeMutableBytes { (dst: UnsafeMutableRawBufferPointer) in
        let d = dst.bindMemory(to: UInt8.self)
        let n = UInt32(f * f)
        for oy in 0..<oh {
            for ox in 0..<ow {
                var acc: UInt32 = 0
                for dy in 0..<f {
                    let row = px + (y0 + oy * f + dy) * bytesPerRow + (x0 + ox * f) * 4
                    for dx in 0..<f {
                        let p = row + dx * 4   // B G R A
                        acc += (UInt32(p[2]) * 77 + UInt32(p[1]) * 150 + UInt32(p[0]) * 29) >> 8
                    }
                }
                d[oy * ow + ox] = UInt8(min(acc / n, 255))
            }
        }
    }
    return GreyFrame(data: out, width: ow, height: oh)
}

/// Grey frame of a CGImage (self-test and stills), through the same conversion as the stream.
func greyFrame(_ img: CGImage, region: CGRect?) -> GreyFrame? {
    let w = img.width, h = img.height
    guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                              space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
    else { return nil }
    ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
    guard let base = ctx.data else { return nil }
    return greyFrame(base: UnsafeRawPointer(base), width: w, height: h, bytesPerRow: ctx.bytesPerRow, region: region)
}

/// Streams one window. Frames arrive on a private queue; a frame is dropped while the previous
/// one is still being measured, so the service never falls behind.
final class WindowStreamer: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private var stream: SCStream?
    private let queue = DispatchQueue(label: "pl.alach.collimate.capture")
    private let lock = NSLock()
    private var busy = false
    private var _region: CGRect?
    private let send: @Sendable (GreyFrame) async -> Void
    private let failed: @Sendable (String) -> Void
    private(set) var frames = 0

    init(send: @escaping @Sendable (GreyFrame) async -> Void, failed: @escaping @Sendable (String) -> Void) {
        self.send = send
        self.failed = failed
    }

    var region: CGRect? {
        get { lock.withLock { _region } }
        set { lock.withLock { _region = newValue } }
    }

    @MainActor func start(window: SCWindow, fps: Int = 5) async throws {
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let cfg = SCStreamConfiguration()
        let scale = CGFloat(filter.pointPixelScale)
        cfg.width = max(64, Int(window.frame.width * scale))
        cfg.height = max(64, Int(window.frame.height * scale))
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(fps))
        cfg.showsCursor = false
        cfg.queueDepth = 3
        let s = SCStream(filter: filter, configuration: cfg, delegate: self)
        try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        try await s.startCapture()
        stream = s
    }

    func stop() async {
        try? await stream?.stopCapture()
        stream = nil
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sb.isValid,
              let attachments = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = attachments.first?[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete,
              let pb = CMSampleBufferGetImageBuffer(sb) else { return }
        let skip: Bool = lock.withLock { if busy { return true }; busy = true; return false }
        if skip { return }
        CVPixelBufferLockBaseAddress(pb, .readOnly)
        var frame: GreyFrame?
        if let base = CVPixelBufferGetBaseAddress(pb) {
            frame = greyFrame(base: UnsafeRawPointer(base), width: CVPixelBufferGetWidth(pb), height: CVPixelBufferGetHeight(pb),
                              bytesPerRow: CVPixelBufferGetBytesPerRow(pb), region: region)
        }
        CVPixelBufferUnlockBaseAddress(pb, .readOnly)
        guard let frame else { lock.withLock { busy = false }; return }
        frames += 1
        Task {
            await send(frame)
            lock.withLock { busy = false }
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        failed("Live capture stopped: \(error.localizedDescription)")
    }
}

/// On-screen windows of other apps, capture programs first. Throws when Screen Recording is not
/// allowed for this app.
func capturableWindows() async throws -> (list: [CaptureWindow], byID: [CGWindowID: SCWindow]) {
    let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    let me = Bundle.main.bundleIdentifier
    let mine = ProcessInfo.processInfo.processIdentifier
    var list: [CaptureWindow] = [], byID: [CGWindowID: SCWindow] = [:]
    for w in content.windows where w.windowLayer == 0 && w.frame.width >= 200 && w.frame.height >= 150 {
        guard let app = w.owningApplication else { continue }
        let own = app.processID == mine || app.bundleIdentifier == me
        if own && w.title != SimulatorWindow.title { continue }   // only our practice window
        let name = app.applicationName
        let pref = ScreenAccess.preferredApps.contains { name.localizedCaseInsensitiveContains($0) }
        list.append(CaptureWindow(id: w.windowID, app: name, title: w.title ?? "", size: w.frame.size, preferred: pref))
        byID[w.windowID] = w
    }
    list.sort { ($0.preferred ? 0 : 1, $0.app, $0.title) < ($1.preferred ? 0 : 1, $1.app, $1.title) }
    return (list, byID)
}
