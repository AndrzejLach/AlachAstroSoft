import AppKit
import SwiftUI

/// Practice window for the live path: shows the service's hidden rig (`/api/collimate/simframe`)
/// the way a capture program shows its camera, with a preview on the left and a side panel of
/// labels on the right. The Collimate tab captures this window through ScreenCaptureKit exactly
/// like ASICap's, so the crop to the preview, measurement, probes and advice all run for real.
@MainActor enum SimulatorWindow {
    nonisolated static let title = "Star simulator"
    private static var window: NSWindow?

    static func show(service: DerotService) {
        if let w = window { w.orderFront(nil); return }
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 860, height: 540),
                         styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = title
        w.isReleasedWhenClosed = false
        w.appearance = NSAppearance(named: .darkAqua)
        w.contentView = NSHostingView(rootView: SimulatorPreview(service: service))
        if let main = NSApp.mainWindow {   // beside the app, so both can be watched
            w.setFrameTopLeftPoint(NSPoint(x: main.frame.minX + 40, y: main.frame.maxY - 60))
        } else {
            w.center()
        }
        w.orderFront(nil)
        window = w
    }

    static func close() {
        window?.close()
        window = nil
    }

    static var isOpen: Bool { window?.isVisible == true }
}

private struct SimulatorPreview: View {
    let service: DerotService
    @State private var image: NSImage?
    @State private var frames = 0

    var body: some View {
        HStack(spacing: 0) {
            ZStack {
                Color.black
                if let image {
                    Image(nsImage: image).resizable().interpolation(.medium).aspectRatio(contentMode: .fit)
                } else {
                    Text("Waiting for the simulated camera…").foregroundStyle(.gray)
                }
            }
            VStack(alignment: .leading, spacing: 14) {
                Text("Simulated camera").font(.headline)
                LabeledContent("Exposure", value: "20 ms")
                LabeledContent("Gain", value: "300")
                LabeledContent("Frames", value: "\(frames)")
                Divider()
                Text("A hidden telescope with a random camera rotation, mirror and screw response. Turn the screws in the Collimate tab: the star here follows.")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
            }
            .font(.callout)
            .padding(16)
            .frame(width: 210)
            .background(Color(white: 0.17))
        }
        .task {
            while !Task.isCancelled {
                if let data = try? await service.getData("api/collimate/simframe"), let img = NSImage(data: data) {
                    image = img
                    frames += 1
                }
                try? await Task.sleep(for: .milliseconds(200))
            }
        }
    }
}
