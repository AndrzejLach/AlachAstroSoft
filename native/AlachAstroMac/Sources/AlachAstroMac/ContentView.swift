import SwiftUI

struct ContentView: View {
    @Environment(SessionStore.self) private var store
    @State private var showInspector = true

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            FrameList()
                .navigationSplitViewColumnWidth(min: 240, ideal: 290)
        } detail: {
            FrameStage()
                .inspector(isPresented: $showInspector) {
                    MeasurementInspector()
                        .inspectorColumnWidth(min: 220, ideal: 260)
                }
        }
        .navigationTitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "AlachAstroSoft")
        .navigationSubtitle("\(store.frames.count) frames · Measure")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Button { store.chooseFolder() } label: {
                    Label("Open Session", systemImage: "folder")
                }
            }
            ToolbarItemGroup(placement: .principal) {
                Picker("Tab", selection: .constant(1)) {
                    Text("Night").tag(0)
                    Text("Measure").tag(1)
                    Text("Derotate").tag(2)
                    Text("Process").tag(3)
                    Text("Ephemeris").tag(4)
                }
                .pickerStyle(.segmented)
                .fixedSize()
            }
            ToolbarItemGroup(placement: .primaryAction) {
                Toggle(isOn: $store.showOutline) {
                    Label("Outline", systemImage: "circle.dashed")
                }
                Toggle(isOn: $store.showMoons) {
                    Label("Moons", systemImage: "moonphase.first.quarter")
                }
                Button {
                    store.fitPlanet.toggle()
                } label: {
                    Label(store.fitPlanet ? "Whole Frame" : "Fit Planet",
                          systemImage: store.fitPlanet ? "arrow.up.left.and.arrow.down.right"
                                                       : "scope")
                }
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: {
                    Label("Inspector", systemImage: "sidebar.trailing")
                }
            }
        }
        .task(id: store.selection) { await store.load(store.selection) }
    }
}

struct FrameList: View {
    @Environment(SessionStore.self) private var store

    var body: some View {
        @Bindable var store = store
        List(selection: $store.selection) {
            Section(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "No session") {
                ForEach(store.frames) { f in
                    FrameRowView(frame: f).tag(f.id)
                }
            }
        }
        .overlay {
            if store.frames.isEmpty {
                ContentUnavailableView {
                    Label("No Session", systemImage: "moon.stars")
                } description: {
                    Text(store.error ?? "Open a night folder to list its stacks.")
                } actions: {
                    Button("Open Session…") { store.chooseFolder() }
                        .buttonStyle(.glassProminent)
                }
            }
        }
    }
}

struct FrameRowView: View {
    let frame: FrameRow

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: icon)
                .foregroundStyle(tint)
                .frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(frame.clock + " UT")
                    .font(.body.monospacedDigit().weight(.medium))
                Text(frame.name)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer(minLength: 4)
            if let q = frame.quality {
                Text(q, format: .number.precision(.fractionLength(2)))
                    .font(.caption.monospacedDigit())
                    .padding(.horizontal, 7).padding(.vertical, 2)
                    .background(tint.opacity(0.18), in: Capsule())
            }
        }
        .padding(.vertical, 2)
    }

    private var icon: String {
        switch frame.status {
        case "unmeasured": "circle.dotted"
        case "review": "exclamationmark.triangle.fill"
        case "manual": "hand.point.up.left.fill"
        default: frame.paired ? "square.on.square" : "checkmark.circle.fill"
        }
    }

    private var tint: Color {
        switch frame.status {
        case "review": .run
        case "unmeasured": .secondary
        default: .astro
        }
    }
}
