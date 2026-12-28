import AppKit
import SwiftUI

/// Where a night stands, from `GET /api/session/status` (service/session_api.py).
struct SessionStep: Decodable, Sendable, Hashable {
    let state: String          // todo | done | review | stale
    let text: String
    let folder: String
    let count: Int
    let review: Int?
    let newest: String?
}

struct SessionStatus: Decodable, Sendable {
    let root: String
    let name: String
    let stacks: String?
    let capture: String?       // the SER/AVI file the session was opened with (Stack selects it)
    let captures: [String]?    // every SER/AVI of the session's folder
    let kind: String           // captures | stacks | empty
    let steps: [String: SessionStep]
    let next: String?
    let maps: Int

    func step(_ t: AppTab) -> SessionStep? {
        switch t {
        case .stack: steps["stack"]
        case .measure: steps["measure"]
        case .derotate: steps["derotate"]
        case .process: steps["process"]
        case .night: steps["capture"]
        default: nil
        }
    }
}

/// What a step loaded on its own from the step before it (shown as a banner with "Undo").
struct Handoff: Equatable {
    let text: String
    let previous: String?   // the folder the step showed before, to go back to
}

/// The night every step works on (docs/design/ux-audit.md, phase 1). ⌘O or any step's Open sets it;
/// each step opens its own part when it is next shown (`take`), so opening a night costs one small
/// request, not a load in every tab. Jobs finishing refresh the status the step bar shows.
@MainActor @Observable
final class SessionStore {
    let service: DerotService
    var root: String?
    var status: SessionStatus?
    /// Bumped when the user opens another night: each step reloads once (`take`).
    var rev = 0
    var notes: [AppTab: Handoff] = [:]
    /// Captures left out by their tick (Stack's list, Session's list): Analyse, Stack and Process
    /// night use the others. A session opened with one SER/AVI starts with only that one ticked.
    private(set) var unticked: Set<String> = []
    var recent: [String] = UserDefaults.standard.stringArray(forKey: "recentSessions") ?? []
    @ObservationIgnored private var handled: [AppTab: Int] = [:]

    init(service: DerotService) { self.service = service }

    var name: String? { status?.name ?? root.map { URL(fileURLWithPath: $0).lastPathComponent } }

    /// The user opened a night (⌘O, Open Recent, Overview's drop).
    func open(_ path: String) async {
        root = path
        await refresh()
        root = status?.root ?? path
        rev += 1
        notes = [:]
        unticked = status?.capture.map { one in Set(status?.captures ?? []).subtracting([one]) } ?? []
        remember(root ?? path)
    }

    /// A step opened a folder by hand: it becomes the session (that step is already showing it).
    func adopt(_ path: String, by tab: AppTab) async {
        if let r = root, path.hasPrefix(r) { await refresh(); return }
        await open(path)
        handled[tab] = rev
    }

    func ticked(_ paths: [String]) -> [String] { paths.filter { !unticked.contains($0) } }

    func tick(_ paths: [String], _ on: Bool) {
        if on { unticked.subtract(paths) } else { unticked.formUnion(paths) }
    }

    func refresh() async {
        guard let r = root else { status = nil; return }
        status = try? await service.getJSON("api/session/status", ["folder": r])
    }

    /// The folder `tab` should open for the current session, once per session.
    func take(_ tab: AppTab) -> String? {
        guard root != nil, handled[tab] != rev else { return nil }
        handled[tab] = rev
        return folder(for: tab)
    }

    func folder(for tab: AppTab) -> String? {
        guard let s = status else { return root }
        switch tab {
        case .stack: return s.kind == "captures" ? (s.capture ?? s.root) : nil
        case .measure, .derotate, .maps, .simulation: return s.stacks
        case .process: return (s.steps["derotate"]?.count ?? 0) > 0 ? s.steps["derotate"]?.folder : nil
        default: return s.root
        }
    }

    /// Self-tests, snapshots and benchmarks share the user's preferences (cfprefsd), so they never
    /// add their scratch folders to Recent.
    private func remember(_ path: String) {
        guard !AppModel.automated else { return }
        recent.removeAll { $0 == path }
        recent.insert(path, at: 0)
        recent = Array(recent.prefix(8))
        UserDefaults.standard.set(recent, forKey: "recentSessions")
        NSDocumentController.shared.noteNewRecentDocumentURL(URL(fileURLWithPath: path))
    }
}

/// The second row under the toolbar of every view: the views of the current area (the toolbar's switcher
/// only picks Observe / Develop / Explore). In Develop the views are the night's steps, each with its state,
/// joined by chevrons, plus "Next"; in Observe and Explore each view with a short description (owner, 2026-12-12).
struct StepBar: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let s = app.session.status
        let area = app.tab.area
        // the views centred under the toolbar (owner), "Next" on the right
        HStack(spacing: 6) {
            ForEach(area.tabs) { t in
                if area == .process, t != .night { Image(systemName: "chevron.compact.right").foregroundStyle(.tertiary).accessibilityHidden(true) }
                StepButton(tab: t, step: area == .process ? s?.step(t) : nil, current: app.tab == t) { app.select(t) }
            }
        }
        .frame(maxWidth: .infinity)
        .overlay(alignment: .trailing) {
            if area == .process, let n = s?.next, let t = Self.tab(n), t != app.tab {
                Button { app.select(t) } label: {
                    Label("Next: \(t.title)", systemImage: "arrow.right")
                }
                .buttonStyle(.glassProminent)
                .controlSize(.small)
                .hint(s?.step(t)?.text ?? "")
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 6)
        .background(.bar)
    }

    static func tab(_ step: String) -> AppTab? {
        ["stack": .stack, "measure": .measure, "derotate": .derotate, "process": .process][step]
    }
}

private struct StepButton: View {
    let tab: AppTab
    let step: SessionStep?
    let current: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: icon).foregroundStyle(tint).font(.system(size: 12, weight: .semibold))
                VStack(alignment: .leading, spacing: 0) {
                    Text(tab.title).font(Theme.brand(12, current ? .semibold : .medium))
                    // where the step stands once a night is open, else what it does
                    Text(tab != .night ? step?.text ?? tab.blurb : tab.blurb)
                        .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(current ? Theme.astro.opacity(0.18) : .clear, in: .rect(cornerRadius: 7))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .hint("\(tab.title)\(tab.digit.map { " (⌘\($0))" } ?? "")\(step.map { ": \($0.text)" } ?? "")")
        .accessibilityLabel(tab.area == .process ? "\(tab.title) step" : tab.title)
        .accessibilityValue(step.map { "\(stateWord), \($0.text)" } ?? "")
        .accessibilityAddTraits(current ? .isSelected : [])
    }

    private var stateWord: String {
        switch step?.state { case "done": "done"; case "review": "needs a look"; case "stale": "out of date"; default: "to do" }
    }

    private var icon: String {
        if tab == .night || tab.area != .process { return tab.symbol }
        switch step?.state {
        case "done": return "checkmark.circle.fill"
        case "review": return "exclamationmark.circle.fill"
        case "stale": return "arrow.clockwise.circle"
        default: return "circle"
        }
    }

    private var tint: Color {
        switch step?.state {
        case "done": Theme.ink
        case "review", "stale": Theme.run
        default: .secondary
        }
    }
}

/// "Loaded … from the step before · Undo": a step that changed what it shows on its own says so.
struct HandoffBanner: View {
    let tab: AppTab
    var undo: (String) -> Void
    @Environment(AppModel.self) private var app

    var body: some View {
        if let h = app.session.notes[tab] {
            HStack(spacing: 10) {
                Label(h.text, systemImage: "arrow.down.forward.circle").font(.callout).lineLimit(2)
                if let p = h.previous {
                    Button("Undo") { app.session.notes[tab] = nil; undo(p) }.controlSize(.small)
                        .hint("Back to \(URL(fileURLWithPath: p).lastPathComponent)")
                }
                Button { app.session.notes[tab] = nil } label: { Image(systemName: "xmark") }
                    .buttonStyle(.borderless).accessibilityLabel("Dismiss")
            }
            .padding(.horizontal, 14).padding(.vertical, 8)
            .glassEffect(.regular, in: .capsule)
            .padding(.top, 12)
            .task(id: h) {
                try? await Task.sleep(for: .seconds(12))
                if app.session.notes[tab] == h { app.session.notes[tab] = nil }
            }
        }
    }
}

/// The tick of one capture: what Analyse, Stack and Process night work on.
struct CaptureTick: View {
    let path: String
    let name: String
    @Environment(AppModel.self) private var app

    var body: some View {
        Toggle(name, isOn: Binding(get: { !app.session.unticked.contains(path) }, set: { app.session.tick([path], $0) }))
            .toggleStyle(.checkbox)
            .accessibilityLabel("Use \(name)")
            .hint("Use this capture", "Analyse, Stack and Process night work on the ticked captures.")
    }
}

/// "2 of 5 ticked · All · None" over a list of captures.
struct CaptureTickBar: View {
    let paths: [String]
    @Environment(AppModel.self) private var app

    var body: some View {
        let n = app.session.ticked(paths).count
        HStack(spacing: 8) {
            Text("\(n) of \(paths.count) ticked").monospacedDigit().foregroundStyle(.secondary)
            Button("All") { app.session.tick(paths, true) }.disabled(n == paths.count)
            Button("None") { app.session.tick(paths, false) }.disabled(n == 0)
        }
        .font(.caption).buttonStyle(.borderless)
    }
}

extension View {
    /// The second row (StepBar) above a view's stage and its hand-off banner on top of the stage.
    func viewBar(_ tab: AppTab, undo: @escaping (String) -> Void = { _ in }) -> some View {
        self
            .overlay(alignment: .top) { HandoffBanner(tab: tab, undo: undo) }
            .safeAreaInset(edge: .top, spacing: 0) { StepBar() }
    }
}
