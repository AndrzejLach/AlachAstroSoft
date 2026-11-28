import AppKit
import Observation

@MainActor @Observable
final class SessionStore {
    let service = DerotService()
    var folder: String?
    var frames: [FrameRow] = []
    var selection: FrameRow.ID?
    var detail: FrameDetail?
    var image: NSImage?
    var loading = false
    var error: String?

    var showOutline = true
    var showMoons = true
    var fitPlanet = true

    func open(_ path: String) async {
        folder = path
        error = nil
        loading = true
        defer { loading = false }
        do {
            let s = try await service.session(path)
            frames = s.frames
            UserDefaults.standard.set(path, forKey: "lastFolder")
            selection = frames.first?.id
        } catch {
            self.error = error.localizedDescription
        }
    }

    func load(_ id: FrameRow.ID?) async {
        guard let id else { detail = nil; image = nil; return }
        do {
            async let d = service.frame(id)
            async let png = service.preview(id)
            let (det, data) = try await (d, png)
            guard selection == id else { return }  // user moved on
            detail = det
            image = NSImage(data: data)
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.prompt = "Open Session"
        if panel.runModal() == .OK, let url = panel.url {
            Task { await open(url.path) }
        }
    }
}
