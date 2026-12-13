import SwiftUI

/// Measure tab: frame list (sidebar), outline editor (stage), measurement inspector.
struct MeasureView: View {
    @Environment(MeasureStore.self) private var store
    @Environment(AppModel.self) private var app
    @State private var showInspector = true
    private func openInput(_ p: String) async { await store.openInput(p, app: app) }

    var body: some View {
        @Bindable var store = store
        NavigationSplitView {
            FrameList()
                .sidebarTop {
                    OpenControl(title: "Open stacks…", accept: MeasureStore.accept, current: store.folder,
                                hint: "A folder of stacks (the night), or one image: its folder opens with it selected. You can also drop it on this panel.") { p in
                        Task { await openInput(p) }
                    }
                }
                .openDrop(MeasureStore.accept) { p in Task { await openInput(p) } }
                .sidebarColumn()
        } detail: {
            MeasureStage()
                .viewBar(.measure) { p in Task { await store.open(p) } }
                .inspector(isPresented: $showInspector) {
                    MeasureInspector()
                        .inspectorColumn()
                }
        }
        .navigationTitle(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "AlachAstroSoft")
        .navigationSubtitle(store.status)
        .task(id: store.folder) { await app.uvir.refreshIfNeeded(store.folder) }
        .task(id: app.session.rev) {
            if let f = app.session.take(.measure), f != store.folder { await store.open(f) }
        }
        .task {
            // the previous step's outcome: the stacks the Stack tab just made (newest AS_P<pct> / AS_F<n>)
            let s = app.stack
            if let root = s.outcomeFolder, s.outcomeGen != store.handedGen {
                store.handedGen = s.outcomeGen
                let fm = FileManager.default
                let dirs = ((try? fm.contentsOfDirectory(atPath: root)) ?? []).filter { $0.hasPrefix("AS_P") || $0.hasPrefix("AS_F") }
                    .map { root + "/" + $0 }
                let newest = dirs.max { a, b in
                    let da = (try? fm.attributesOfItem(atPath: a)[.modificationDate] as? Date) ?? .distantPast
                    let db = (try? fm.attributesOfItem(atPath: b)[.modificationDate] as? Date) ?? .distantPast
                    return da < db
                }
                if let f = newest {
                    let before = store.folder
                    await store.open(f)
                    app.session.notes[.measure] = Handoff(text: "Opened the stacks Stack just made (\(URL(fileURLWithPath: f).lastPathComponent))", previous: before)
                    await app.session.adopt(f, by: .measure)
                }
            }
        }
        .toolbar {
            ToolbarItem(placement: .principal) { TabPicker() }
            if app.uvir.venus {
                ToolbarItem(placement: .primaryAction) {
                    Button { Task { await app.uvir.openTable(for: store.folder) } } label: {
                        Label("Filters", systemImage: "camera.filters")
                    }
                    .hint("Venus: UV or IR per stack (suggested from the IR ghost), and the ghost removal")
                }
            }
            ToolbarItemGroup(placement: .primaryAction) {
                Button { store.undo() } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                    .keyboardShortcut("z").disabled(!store.canUndo).hint("Undo the last outline change (⌘Z)")
                Button { store.redo() } label: { Label("Redo", systemImage: "arrow.uturn.forward") }
                    .keyboardShortcut("z", modifiers: [.command, .shift]).disabled(!store.canRedo).hint("Redo (⇧⌘Z)")
                Toggle(isOn: $store.showRaw) { Label("Raw", systemImage: "square.on.square") }
                    .disabled(!(store.current?.paired ?? false))
                    .hint("Show the raw stack of the pair (the outline is the same)")
                Toggle(isOn: $store.showMoons) { Label("Moons", systemImage: "moon.stars") }
                    .hint("Brighten faint moons in the view; the planet is left as is")
                Toggle(isOn: $store.showEdges) { Label("RGB edges", systemImage: "camera.filters") }
                    .hint("Each colour channel's edges in its own colour: white = aligned, fringes = shift")
                Toggle(isOn: $store.showOutline) { Label("Outline", systemImage: "circle.dashed") }
                    .hint("Show the outline frame")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await store.autoMeasureAll() } } label: {
                    Label("Auto-measure all", systemImage: "wand.and.stars")
                }
                .hint("Auto-measure all", "Fit the outline on every stack of the folder and write the measurements.")
                .labelStyle(.titleAndIcon)
                .buttonStyle(.glassProminent)
                .tint(Theme.astro)
                .disabled(store.frames.isEmpty || (store.job != nil && store.job?.finished == nil))
                .hint("Measure every stack of the folder and write the sidecars")
            }
            ToolbarSpacer(.fixed)
            ToolbarItem(placement: .primaryAction) {
                Button { showInspector.toggle() } label: { Label("Inspector", systemImage: "sidebar.trailing") }
                    .hint("Inspector", "Show or hide the panel on the right.")
            }
        }
    }
}

// MARK: - sidebar

struct FrameList: View {
    @Environment(MeasureStore.self) private var store
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var store = store
        List(selection: $store.selection) {
            Section {
                ForEach(store.shownFrames) { f in
                    FrameRowView(frame: f, edited: store.hasDraft(f.id), service: store.service,
                                 filter: app.uvir.filters[f.name]).tag(f.id)
                }
            } header: {
                HStack {
                    Text(store.folder.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "No session")
                    Spacer()
                    if !store.frames.isEmpty {
                        Picker("Show", selection: $store.filter) {
                            Text("All").tag("all")
                            Text("To review (\(store.reviewCount))").tag("review")
                            Text("Fixed by hand").tag("manual")
                        }
                        .labelsHidden().fixedSize().controlSize(.small)
                        .hint("Show every stack, only those that need a look, or those fixed by hand")
                    }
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
                    Button("Open Session…") { app.openSession() }.buttonStyle(.glassProminent).alachTint()
                }
            }
        }
    }
}

struct FrameRowView: View {
    let frame: FrameRow
    var edited = false
    let service: DerotService
    var filter: String?   // Venus: UV | IR

    var body: some View {
        HStack(spacing: 10) {
            Thumbnail(path: frame.path, service: service)
                .overlay(alignment: .bottomTrailing) {
                    Image(systemName: icon).font(.system(size: 11, weight: .bold)).foregroundStyle(tint)
                        .background(Circle().fill(Theme.panel).padding(-1.5))
                        .offset(x: 4, y: 4)
                }
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(frame.clock + " UT").font(Theme.brand(13, .medium).monospacedDigit())
                    if let filter { FilterChip(filter: filter) }
                    if edited {
                        Circle().fill(Theme.run).frame(width: 6, height: 6).hint("Unsaved outline edits")
                    }
                }
                Text(frame.name).font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 4)
            VStack(alignment: .trailing, spacing: 3) {
                badge
                if frame.paired {
                    Text("raw + conv").font(.caption2).foregroundStyle(.secondary)
                        .hint("Measured on the sharpened twin; the raw stack gets the same outline")
                }
            }
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder private var badge: some View {
        let label: String = switch frame.status {
        case "unmeasured": "·"
        case "review": "review"
        case "manual": "manual"
        default: frame.quality.map { String(format: "%.2f", $0) } ?? frame.status
        }
        Text(label)
            .font(.caption.monospacedDigit().weight(frame.status == "review" ? .semibold : .regular))
            .padding(.horizontal, 7).padding(.vertical, 2)
            .background(tint.opacity(0.18), in: Capsule())
    }

    private var icon: String {
        switch frame.status {
        case "unmeasured": "circle.dotted"
        case "review": "exclamationmark.triangle.fill"
        case "manual": "hand.point.up.left.fill"
        default: "checkmark.circle.fill"
        }
    }

    private var tint: Color {
        switch frame.status {
        case "review": Theme.run
        case "unmeasured": .secondary
        case "manual": Theme.ink
        default: .secondary
        }
    }
}

// MARK: - stage

struct MeasureStage: View {
    @Environment(MeasureStore.self) private var store

    var body: some View {
        let d = store.detail
        ImageStage(
            image: store.image,
            pixelSize: CGSize(width: d?.width ?? 0, height: d?.height ?? 0),
            camera: store.camera,
            fitRect: store.planetRect,
            handlers: StageHandlers(
                drag: { delta in store.edit { $0.centerX += delta.width; $0.centerY += delta.height } },
                canDrag: { store.outline != nil },
                shiftScroll: { dir in store.edit { $0.eqRadiusPx *= 1 + 0.002 * dir } },
                key: { store.handleKey($0) })
        ) { cam in
            if store.showOutline, let o = store.overlay {
                OutlineLayer(overlay: o, camera: cam, map: store.transformFor(o),
                             review: store.detail?.payload.measurement?.needsReview ?? false)
            }
        }
        .overlay {
            if store.image == nil && store.selection != nil { ProgressView() }
        }
        .overlay(alignment: .topTrailing) {
            ZoomControls(camera: store.camera, fitRect: store.planetRect).padding(14)
        }
        .overlay(alignment: .bottom) {
            Group {
                if let j = store.job { JobProgressView(job: j) { store.cancelJob() } }
                else if let o = store.outline { OutlineHUD(o: o, dirty: store.isDirty) }
            }
            .padding(.bottom, 18)
            .animation(.smooth, value: store.job == nil)
        }
        .overlay(alignment: .top) {
            if let e = store.error {
                Label(e, systemImage: "exclamationmark.triangle")
                    .font(.callout)
                    .padding(.horizontal, 14).padding(.vertical, 8)
                    .glassEffect(.regular.tint(Theme.err.opacity(0.35)), in: .capsule)
                    .padding(.top, 12)
                    .onTapGesture { store.error = nil }
            }
        }
    }
}

/// Limb + axes (astro teal), rings + moons (run orange), drawn on the black plate.
struct OutlineLayer: View {
    let overlay: Overlay
    let camera: StageCamera
    let map: (@Sendable (Double, Double) -> (Double, Double))?
    var review = false

    var body: some View {
        let t = camera.xform
        let map = map
        let overlay = overlay
        let review = review
        Canvas { ctx, _ in
            func pt(_ p: [Double]) -> CGPoint {
                let (x, y) = map?(p[0], p[1]) ?? (p[0], p[1])
                return t.toView(x, y)
            }
            func line(_ pts: [[Double]], closed: Bool) -> Path {
                var path = Path()
                path.addLines(pts.map(pt))
                if closed { path.closeSubpath() }
                return path
            }
            let limbColor = review ? Theme.runOnPlate : Theme.astroOnPlate
            ctx.stroke(line(overlay.limb, closed: true), with: .color(limbColor), lineWidth: 1.4)
            let guide = StrokeStyle(lineWidth: 1, dash: [4, 3])
            ctx.stroke(line(overlay.equator, closed: false), with: .color(limbColor.opacity(0.75)), style: guide)
            ctx.stroke(line(overlay.meridian, closed: false), with: .color(limbColor.opacity(0.75)), style: guide)
            for r in overlay.rings {
                ctx.stroke(line(r.points, closed: false), with: .color(Theme.runOnPlate.opacity(0.85)), lineWidth: 1)
            }
            for m in overlay.moons {
                let c = pt([m.x, m.y])
                ctx.stroke(Path(ellipseIn: CGRect(x: c.x - 7, y: c.y - 7, width: 14, height: 14)),
                           with: .color(Theme.skyInk), lineWidth: 1.2)
                ctx.draw(Text(m.name).font(.caption2.weight(.medium)).foregroundStyle(Theme.skyInk),
                         at: CGPoint(x: c.x, y: c.y - 15))
            }
        }
    }
}

struct OutlineHUD: View {
    let o: Outline
    var dirty = false

    var body: some View {
        GlassEffectContainer(spacing: 10) {
            HStack(spacing: 10) {
                chip("scope", String(format: "%.2f, %.2f px", o.centerX, o.centerY))
                chip("circle", String(format: "R %.2f px", o.eqRadiusPx))
                chip("location.north.line", String(format: "N %+.1f°%@", o.rotationDeg, o.mirrored ? " · mirrored" : ""))
                if dirty { chip("pencil", "unsaved · ↩ accept", tint: Theme.run) }
            }
        }
    }

    private func chip(_ symbol: String, _ text: String, tint: Color? = nil) -> some View {
        Label(text, systemImage: symbol)
            .font(Theme.brand(13).monospacedDigit())
            .padding(.horizontal, 14).padding(.vertical, 8)
            .glassEffect(tint.map { .regular.tint($0.opacity(0.35)) } ?? .regular, in: .capsule)
    }
}

// MARK: - inspector

struct MeasureInspector: View {
    @Environment(MeasureStore.self) private var store
    @AppStorage("advanced.measure") private var advanced = false

    var body: some View {
        Form {
            InspectorMode(advanced: $advanced)
            if let d = store.detail {
                Section { header(d) }
                // the actions first, where they stay put whatever is open below (ux-audit-2 I6)
                Section {
                    Button { Task { await store.autofitCurrent() } } label: {
                        Label(store.busy ? "Fitting…" : "Auto-fit this frame", systemImage: "scope")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.glass).tint(nil)
                    .disabled(store.busy)
                    Button { Task { await store.acceptAndNext() } } label: {
                        Label(store.reviewCount > 0 ? "Accept & next to review" : "Accept & next", systemImage: "checkmark")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.glassProminent)
                    .tint(Theme.astro)
                    .keyboardShortcut(.return, modifiers: .command)
                    .disabled(store.outline == nil && store.current.map { $0.id == store.frames.last?.id } ?? true)
                }
                if advanced, store.outline != nil {
                    Section("Outline") {
                        OutlineSlider(label: "Centre x", key: \.centerX, range: store.ranges.x, step: 0.05, decimals: 2)
                        OutlineSlider(label: "Centre y", key: \.centerY, range: store.ranges.y, step: 0.05, decimals: 2)
                        OutlineSlider(label: "Radius", key: \.eqRadiusPx, range: store.ranges.r, step: 0.05, decimals: 2)
                        OutlineSlider(label: "North (°)", key: \.rotationDeg, range: -180...180, step: 0.1, decimals: 1)
                        Toggle("Mirrored (E-W)", isOn: Binding(
                            get: { store.outline?.mirrored ?? false },
                            set: { v in store.edit { $0.mirrored = v } }))
                        Button("Reset outline", systemImage: "arrow.counterclockwise") { store.resetOutline() }
                            .disabled(store.outline == store.fitted)
                            .hint("Back to the measurement this frame had when you opened it")
                    }
                }
                if advanced, let e = d.payload.measurement?.ephemeris {
                    Section("Ephemeris") {
                        ForEach((e.cm ?? [:]).sorted(by: { $0.key < $1.key }), id: \.key) { k, v in
                            LabeledContent("CM \(k)", value: String(format: "%.2f°", v))
                        }
                        if let de = e.de { LabeledContent("De", value: String(format: "%+.2f°", de)) }
                        if let ds = e.ds { LabeledContent("Ds", value: String(format: "%+.2f°", ds)) }
                        if let dia = e.eqDiameterArcsec { LabeledContent("Diameter", value: String(format: "%.2f″", dia)) }
                    }
                }
                if store.reviewCount > 0 {
                    Section {
                        HStack {
                            Button("Previous to review", systemImage: "chevron.up") { store.selectReview(forward: false) }
                                .keyboardShortcut(.upArrow, modifiers: .command)
                            Button("Next to review", systemImage: "chevron.down") { store.selectReview() }
                                .keyboardShortcut(.downArrow, modifiers: .command)
                        }
                        .controlSize(.small)
                    }
                }
                Section {
                    DisclosureGroup("Keyboard and mouse") {
                        Text("Drag: move outline · ⇧-scroll: radius · scroll/pinch: zoom · ⌥-drag: pan · ⇧⌘0 fit · ⌘0 100 % · arrows: nudge (⇧ 1 px) · [ ]: rotate · M: mirror · ↩: accept & next · ⌘↓ next to review · ⌘Z undo")
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        .formStyle(.grouped)
    }

    @ViewBuilder private func header(_ d: FrameDetail) -> some View {
        if let m = d.payload.measurement {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(m.target.capitalized).font(Theme.brand(17, .semibold))
                    Spacer()
                    if m.needsReview {
                        Text("review").font(.caption.weight(.semibold))
                            .padding(.horizontal, 8).padding(.vertical, 2)
                            .background(Theme.run.opacity(0.25), in: Capsule())
                    }
                }
                Text("\(m.time.replacingOccurrences(of: "T", with: " ")) UT · \(store.outline == m.outline ? (m.method == "auto" ? "fitted automatically" : "fixed by hand") : "edited") · \(timeSourceWords(m.timeSource))")
                    .font(.caption).foregroundStyle(.secondary)
                Text("\(d.width) × \(d.height) · \(d.dtype)" + (m.quality.map { String(format: " · quality %.2f", $0) } ?? ""))
                    .font(.caption).foregroundStyle(.secondary)
            }
        } else {
            VStack(alignment: .leading, spacing: 4) {
                Text("Not measured").font(Theme.brand(17, .semibold))
                Text("Run Auto-fit this frame, or Auto-measure all.").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

/// Slider + exact field; double-click resets to the fitted value.
struct OutlineSlider: View {
    @Environment(MeasureStore.self) private var store
    let label: String
    let key: WritableKeyPath<Outline, Double>
    let range: ClosedRange<Double>
    let step: Double
    let decimals: Int

    var body: some View {
        let value = Binding<Double>(
            get: { store.outline?[keyPath: key] ?? range.lowerBound },
            set: { store.set(key, $0) })
        let fitted = store.fitted?[keyPath: key]
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(label)
                Spacer()
                TextField(label, value: value, format: .number.precision(.fractionLength(decimals)))
                    .labelsHidden()
                    .multilineTextAlignment(.trailing)
                    .monospacedDigit()
                    .frame(width: 78)
            }
            // double-click the name to go back to the fitted value (a reset arrow on every row was noise, ux-audit-2 I6)
            .contentShape(Rectangle())
            .onTapGesture(count: 2) { if fitted != nil { store.reset(key) } }
            .hint(fitted.map { "Double-click to reset to \(String(format: "%.\(decimals)f", $0)); Reset outline resets all" } ?? "")
            .accessibilityAction(named: "Reset \(label)") { store.reset(key) }
            Slider(value: value, in: range.lowerBound...max(range.upperBound, range.lowerBound + step))
        }
    }
}

/// Small previews for the frame lists, fetched once per file from the service and kept for the session.
@MainActor final class ThumbnailCache {
    static let shared = ThumbnailCache()
    private var images: [String: NSImage] = [:]
    private var loading: [String: Task<NSImage?, Never>] = [:]

    func cached(_ path: String) -> NSImage? { images[path] }

    func image(_ path: String, service: DerotService, side: Int = 96) async -> NSImage? {
        if let i = images[path] { return i }
        if let t = loading[path] { return await t.value }
        let t = Task { () -> NSImage? in
            guard let data = try? await service.getData("api/preview", ["path": path, "max": String(side)]) else { return nil }
            return NSImage(data: data)
        }
        loading[path] = t
        let img = await t.value
        loading[path] = nil
        if let img { images[path] = img }
        return img
    }
}

struct Thumbnail: View {
    let path: String
    let service: DerotService
    var size: CGFloat = 44
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 7).fill(Theme.plate)
            if let image {
                Image(nsImage: image).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                    .clipShape(RoundedRectangle(cornerRadius: 7))
            } else {
                ProgressView().controlSize(.mini)
            }
        }
        .frame(width: size, height: size)
        .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(Theme.line, lineWidth: 0.5))
        .task(id: path) {
            image = ThumbnailCache.shared.cached(path)
            if image == nil { image = await ThumbnailCache.shared.image(path, service: service) }
        }
    }
}

/// "filename" -> "time from the file name" (ux-audit F5: the source read as a bug).
func timeSourceWords(_ s: String) -> String {
    switch s.lowercased() {
    case "filename", "file name", "name": "time from the file name"
    case "ser": "time from the SER frames"
    case "fits", "date-obs": "time from the FITS header"
    case "mtime", "file mtime": "time from the file date (uncertain)"
    case "log", "asicap": "time from the capture log"
    default: "time: \(s)"
    }
}
