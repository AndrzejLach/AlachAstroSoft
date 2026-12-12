import AppKit
import Charts
import SwiftUI

/// The session's frames (left, full height): thumbnail, tick, time, score, fit, RGB shift, stacks.
/// Click a row to preview that frame; the tick decides whether it is stacked.
struct DerotateFrameList: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var selectedRow: String?

    var body: some View {
        List(selection: Binding(get: { selectedRow }, set: { tag in
            selectedRow = tag
            if let f = store.frames.first(where: { $0.tag == tag }) { Task { await store.previewFrame(f) } }
        })) {
            Section {
                ForEach(store.frames) { f in DerotFrameRow(f: f).tag(f.tag) }
            } header: {
                HStack(spacing: 6) {
                    Text(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "Frames")
                    Spacer()
                    Text("Score").frame(width: 34, alignment: .trailing)
                    Text("Fit").frame(width: 36, alignment: .trailing)
                    Text("RGB").frame(width: 28, alignment: .trailing)
                    Color.clear.frame(width: 16)
                }
            }
        }
        .overlay {
            if store.frames.isEmpty {
                ContentUnavailableView {
                    Label("No frames", systemImage: "rotate.3d")
                } description: {
                    Text("Open a night with measured stacks (⌘O).")
                } actions: {
                    Button("Open Session…") { app.openSession() }
                        .buttonStyle(.glassProminent).alachTint()
                }
            }
        }
        .safeAreaInset(edge: .bottom) {
            HStack {
                Button("Auto select") { Task { await store.autoSelect() } }
                    .help("Forget your ticks: leave out flagged and soft frames automatically")
                Spacer()
                Text("min score").foregroundStyle(.secondary)
                TextField("min", value: Binding(get: { store.minSharpness }, set: { v in Task { await store.setMinSharpness(min(max(v, 0), 1)) } }),
                          format: .number.precision(.fractionLength(2)))
                    .labelsHidden().frame(width: 48).multilineTextAlignment(.trailing)
                Stepper("", value: Binding(get: { store.minSharpness }, set: { v in Task { await store.setMinSharpness(min(max(v, 0), 1)) } }), in: 0...1, step: 0.05)
                    .labelsHidden()
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .background(.bar)   // the rows scrolled under it stay hidden (ux-audit F16)
            .disabled(store.frames.isEmpty)
        }
    }
}

struct DerotFrameRow: View {
    @Environment(DerotateStore.self) private var store
    let f: DerotFrame

    var body: some View {
        HStack(spacing: 6) {
            Toggle("", isOn: Binding(get: { f.selected }, set: { _ in Task { await store.toggle(f.tag) } }))
                .labelsHidden().toggleStyle(.checkbox)
                .help(f.why.isEmpty ? "used" : f.why)
            Thumbnail(path: f.conv ?? f.path, service: store.service, size: 34)
                .opacity(f.selected ? 1 : 0.6)
            Text(f.time).font(Theme.brand(13, .medium).monospacedDigit())
                .foregroundStyle(f.selected ? .primary : .secondary)
                .lineLimit(1).fixedSize()
            Spacer(minLength: 4)
            Text("\(f.score)").monospacedDigit().foregroundStyle(f.selected ? .primary : .secondary)
                .frame(width: 34, alignment: .trailing).help("Score")
            Text(f.fit.map { String(format: "%.2f", $0) } ?? "—").monospacedDigit().foregroundStyle(.secondary)
                .frame(width: 36, alignment: .trailing).help("Fit quality")
            Text(f.rgb.map { String(format: "%.1f", $0) } ?? "—").monospacedDigit().foregroundStyle(.secondary)
                .frame(width: 28, alignment: .trailing).help(f.rgbTip ?? "RGB shift |B−R| (px)")
            Image(systemName: f.raw != nil && f.conv != nil ? "square.on.square" : "square")
                .font(.caption).foregroundStyle(.secondary).frame(width: 16)
                .help([f.raw.map { "raw: " + URL(fileURLWithPath: $0).lastPathComponent },
                       f.conv.map { "conv: " + URL(fileURLWithPath: $0).lastPathComponent }].compactMap { $0 }.joined(separator: "\n"))
        }
        .padding(.vertical, 2)
        .help(f.name + (f.why.isEmpty ? "" : " — \(f.why)") + "\nClick to preview")
    }
}
