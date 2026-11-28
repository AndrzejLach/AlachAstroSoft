import AppKit
import ScreenCaptureKit

/// Dev aid for docs screenshots:
///   DEROT_SNAPSHOT=out.png [DEROT_SNAPSHOT_SIZE=1240x780] [DEROT_SNAPSHOT_DARK=1|0] [DEROT_SNAPSHOT_DELAY=8]
/// Captures this app's own window with ScreenCaptureKit (`SCShareableContent.currentProcess`,
/// which needs no Screen Recording permission), so Liquid Glass renders exactly as on screen,
/// then quits. `cacheDisplay` cannot be used: it does not render glass/backdrop layers.
@MainActor enum Snapshot {
    static func schedule(to path: String) {
        let env = ProcessInfo.processInfo.environment
        if env["DEROT_SNAPSHOT_DARK"] == "1" { NSApp.appearance = NSAppearance(named: .darkAqua) }
        if env["DEROT_SNAPSHOT_DARK"] == "0" { NSApp.appearance = NSAppearance(named: .aqua) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            guard let w = NSApp.windows.first(where: { $0.isVisible }) else { return }
            let dims = (env["DEROT_SNAPSHOT_SIZE"] ?? "1240x780").split(separator: "x").compactMap { Double($0) }
            if dims.count == 2 {
                w.setFrame(NSRect(x: 80, y: 80, width: dims[0], height: dims[1]), display: true)
            }
        }
        let delay = Double(env["DEROT_SNAPSHOT_DELAY"] ?? "8") ?? 8
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
            Task { @MainActor in
                do {
                    try await capture(to: path)
                } catch {
                    FileHandle.standardError.write(Data("snapshot failed: \(error)\n".utf8))
                }
                NSApp.terminate(nil)
            }
        }
    }

    private static func capture(to path: String) async throws {
        let content = try await SCShareableContent.currentProcess
        FileHandle.standardError.write(Data("snapshot: sc windows \(content.windows.map { ($0.windowID, $0.frame) }), app \(NSApp.windows.map { ($0.windowNumber, $0.isVisible) })\n".utf8))
        guard let num = NSApp.windows.first(where: { $0.isVisible })?.windowNumber,
              let win = content.windows.first(where: { Int($0.windowID) == num }) ?? content.windows.first
        else { throw CocoaError(.fileNoSuchFile) }
        let filter = SCContentFilter(desktopIndependentWindow: win)
        let cfg = SCStreamConfiguration()
        cfg.width = Int(filter.contentRect.width * CGFloat(filter.pointPixelScale))
        cfg.height = Int(filter.contentRect.height * CGFloat(filter.pointPixelScale))
        cfg.showsCursor = false
        cfg.ignoreShadowsSingleWindow = false
        let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
        let rep = NSBitmapImageRep(cgImage: img)
        try rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
}
