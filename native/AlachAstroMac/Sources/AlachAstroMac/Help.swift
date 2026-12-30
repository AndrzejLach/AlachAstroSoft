import AppKit
import SwiftUI

/// Help menu: the workflow guide, keyboard shortcuts and the command-line equivalents of what the
/// app does (docs/design/ux-audit.md F21, F23). One window, three pages; text only, no web view.
@MainActor enum HelpWindow {
    private static var window: NSWindow?
    private static let model = HelpModel()

    static func show(page: String = "guide") {
        model.page = page
        if let w = window { w.makeKeyAndOrderFront(nil); return }
        let w = NSWindow(contentViewController: NSHostingController(rootView: HelpView().environment(model)))
        w.title = "AlachAstroSoft Help"
        w.styleMask = [.titled, .closable, .resizable, .miniaturizable]
        w.setContentSize(NSSize(width: 720, height: 620))
        w.isReleasedWhenClosed = false
        w.center()
        w.makeKeyAndOrderFront(nil)
        window = w
    }
}

@MainActor @Observable final class HelpModel { var page = "guide" }

struct HelpView: View {
    @Environment(HelpModel.self) private var model

    var body: some View {
        @Bindable var model = model
        VStack(spacing: 0) {
            Picker("Page", selection: $model.page) {
                Text("Workflow").tag("guide"); Text("Keyboard").tag("shortcuts"); Text("Command line").tag("cli")
            }
            .pickerStyle(.segmented).labelsHidden().fixedSize().padding(12)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(Array(Self.pages[model.page, default: []].enumerated()), id: \.offset) { _, e in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(e.0).font(.headline)
                            Text(e.1).font(e.2 ? .body.monospaced() : .body).textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .padding(20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    /// (heading, text, monospaced)
    static let pages: [String: [(String, String, Bool)]] = [
        "guide": [
            ("Three areas", "Observe is the telescope side: Camera (live preview, recording, focus helper, ADC helper) and Collimate. Develop is one night's files, step by step. Explore holds the results: Maps and the globe, Simulation and Ephemeris. Switch with the control in the middle of the toolbar or ⌃⌘1–3.", false),
            ("One night = one session", "Open a night's folder with File → Open Session… (⌘O) or drop it on Session. Every step works on that night: the step bar under the toolbar shows where it stands (✓ done, ! needs a look) and Next takes you on.", false),
            ("Session: the whole night in one go", "Session finds what the folder holds (captures or stacks), says what it will do and why, and runs it all with Process night: stack, measure, derotate and, if you like, process. Afterwards it lists what needs a look with a link to the step that fixes it.", false),
            ("Stack", "Turns SER/AVI captures into stacks: finds the planet in every frame, grades the frames, keeps the best and stacks them. Tick the captures to use; the ticks count for Process night too. All frames slides through a capture frame by frame (← → step, Space plays). Auto picks how many frames to keep; Advanced has the alignment detail and upsampling (drizzle).", false),
            ("Measure", "Fits the planet's outline to every stack. Frames marked \"needs a look\" are listed first with the filter; fix one by dragging the outline (⇧-scroll: size, [ ]: turn) and press ↩ to accept and go to the next one to review (⌘↓ jumps there).", false),
            ("Derotate", "Combines the stacks into one picture at one moment, turning each to that time. The recommendation chooses the stacks, the moment and the window; Use applies it, Derotate (⌘↩) makes the picture.", false),
            ("Process", "Sharpening, noise, brightness and colour. Auto is a good start; the sliders under it adjust it (Sharpen goes to 300 %), and the recipe Punchy asks for more at once. The other tabs hold every tool; Finish is the last touch by hand: tones and a curve, texture and clarity, single colours, crop, turn and size, with presets and a before / after ( \\ ). Save (⌘S) writes a new _proc version, beside the image or in the folder and format set above the button (Apply to folder uses the same); Export… (⇧⌘E) saves a TIFF, PNG or JPEG where you choose. The original never changes. ⌘Z undoes.", false),
            ("Maps and the globe", "Explore → Maps unrolls every stack in use into one map of the planet, with polar views, Saturn's ring map and a 3D globe you can turn and export as an animation.", false),
        ],
        "shortcuts": [
            ("Everywhere", "⌘O open session · ⌃⌘1/2/3 Observe / Develop / Explore · ⌘1–⌘5 Session, Stack, Measure, Derotate, Process · ⌘6 Camera · ⌘7 Collimate · ⌘8 Maps · ⌘9 Simulation · ⌥⌘I inspector · ⌘, settings · ⌘? help", false),
            ("Images", "scroll / pinch zoom · ⌥-drag pan · ⌘+ ⌘− zoom · ⌘0 100 % · ⇧⌘0 fit the planet · double-click fit", false),
            ("Measure", "drag move the outline · ⇧-scroll radius · arrows nudge (⇧ 1 px) · [ ] rotate · M mirror · ↩ accept & next to review · ⌘↓ / ⌘↑ next / previous to review · ⌘Z undo", false),
            ("Develop steps", "⌘↩ run the step (Process night, Derotate) · ⌘S save, ⇧⌘E export (Process) · ⌘Z / ⇧⌘Z undo / redo (Measure, Process)", false),
        ],
        "cli": [
            ("The same work from Terminal", "Every step has a command (in the project folder: uv run derot …). Useful for scripting a season.", false),
            ("Whole night", "derot night <folder> --preset stack-and-derotate", true),
            ("Stack", "derot stack <captures> [--keep 25%]", true),
            ("Measure", "derot measure <folder> [--review]", true),
            ("Derotate", "derot derotate <folder> --preset recommended", true),
            ("Process", "derot process <folder>/derotated --recipe auto", true),
            ("Map and globe", "derot map <folder> · derot globe <folder> · derot map-combine <folders>", true),
            ("Only on the command line", "derot align-rgb <folder> (aligned _rgb copies) · derot analyze <folder> (session report) · derot ingest <captures> --ser (cropped SER) · derot collimate watch <folder> · derot kernels download", true),
        ],
    ]
}
