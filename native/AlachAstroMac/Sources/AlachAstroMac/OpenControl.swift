import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// What a view's open control takes: folders, files of these extensions, or both (owner, 2026-12-13:
/// "where applicable allow always upload file or select folder").
struct OpenAccept: Equatable {
    var folders = true
    var types: [String] = []

    static let images = ["tif", "tiff", "png", "fits", "fit", "fts", "jpg", "jpeg"]
    static let captures = captureExtensions
    /// A night: its folder, or one SER/AVI capture.
    static let session = OpenAccept(folders: true, types: captureExtensions)

    func accepts(_ url: URL) -> Bool {
        if (try? url.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true { return folders }
        return types.contains(url.pathExtension.lowercased())
    }

    /// One open panel for every view: folders and/or files of the given types.
    func choose(prompt: String) -> String? {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = folders
        panel.canChooseFiles = !types.isEmpty
        if !types.isEmpty {
            panel.allowedContentTypes = (folders ? [.folder] : []) + types.compactMap { UTType(filenameExtension: $0) }
        }
        panel.prompt = prompt
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    /// "a folder or one image", for the hint under the button.
    var what: String {
        let ser = types.contains("ser"), img = types.contains("png")
        let files = types.isEmpty ? nil : ser && img ? "a SER/AVI or image" : ser ? "a SER/AVI"
            : img ? "an image" : "a map .tif"
        switch (folders, files) {
        case (true, let f?): return "Folder or \(f)"
        case (true, nil): return "Folder"
        case (false, let f?): return f.prefix(1).uppercased() + f.dropFirst()
        default: return ""
        }
    }
}

/// The open control at the top of a view's left panel: a button (folder and/or file, as `accept`
/// says), what is open now, and a drop target. Drops on the whole left panel work too
/// (`.openDrop`). Neutral glass: the accent belongs to the view's primary action.
struct OpenControl: View {
    let title: String
    let accept: OpenAccept
    var current: String?
    var hint: String?
    var open: (String) -> Void
    @State private var dropping = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button {
                if let p = accept.choose(prompt: "Open") { open(p) }
            } label: {
                Label(title, systemImage: "folder").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass).tint(nil)
            .controlSize(.large)
            .hint(title, hint ?? "\(accept.what). You can also drop it on this panel.")
            HStack(spacing: 4) {
                if let c = current {
                    Image(systemName: isDirectory(c) ? "folder" : "doc").foregroundStyle(.secondary).accessibilityHidden(true)
                    Text(URL(fileURLWithPath: c).lastPathComponent).lineLimit(1).truncationMode(.middle)
                } else {
                    Text("\(accept.what) · or drop here")
                }
            }
            .font(.caption).foregroundStyle(.secondary)
            .help(current ?? "")
        }
        .padding(6)
        .overlay {
            if dropping { RoundedRectangle(cornerRadius: 10).strokeBorder(Theme.astro, lineWidth: 2).allowsHitTesting(false) }
        }
        .openDrop(accept, open: open) { dropping = $0 }
    }
}

extension View {
    /// Drop a folder or file `accept` takes onto this view.
    func openDrop(_ accept: OpenAccept, open: @escaping (String) -> Void,
                  isTargeted: @escaping (Bool) -> Void = { _ in }) -> some View {
        dropDestination(for: URL.self) { urls, _ in
            guard let u = urls.first(where: accept.accepts) else { return false }
            open(u.path)
            return true
        } isTargeted: { isTargeted($0) }
    }

    /// Controls pinned at the top of a view's left panel: its mode switch, then its open control.
    func sidebarTop<C: View>(@ViewBuilder _ content: () -> C) -> some View {
        safeAreaInset(edge: .top, spacing: 0) {
            VStack(alignment: .leading, spacing: 8) { content() }
                .padding(.horizontal, 12).padding(.top, 4).padding(.bottom, 8)
        }
    }
}

func isDirectory(_ p: String) -> Bool {
    var d: ObjCBool = false
    return FileManager.default.fileExists(atPath: p, isDirectory: &d) && d.boolValue
}
