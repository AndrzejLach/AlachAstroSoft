import SwiftUI

/// First launch (and app menu → Getting Started…): what the app needs from a new user. Nothing about
/// anyone's equipment, folders or site is assumed; each row says what it is used for.
struct WelcomeSheet: View {
    @Environment(AppModel.self) private var app
    @State private var site: SiteState?

    var body: some View {
        let eq = app.equipment
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Welcome to AlachAstroSoft").font(.title2.weight(.semibold))
                Text("Three things to set up. You can change them later in Settings (⌘,).")
                    .foregroundStyle(.secondary)
            }
            row(done: eq.state?.configured ?? false, icon: "scope", title: "Telescope and camera",
                detail: equipmentText(eq),
                why: "Image scale, expected planet size, ADC and collimation checks.") {
                Button(eq.state?.configured == true ? "Edit…" : "Set up…") {
                    app.openSettings(eq.state?.configured == true ? "setups" : "scopes")
                }
            }
            row(done: true, icon: "folder", title: "Capture folder", detail: app.capture.root,
                why: "Where the Capture tab records (one folder per planet and night).") {
                Button("Choose…") { if let p = chooseFolder(prompt: "Use") { app.capture.root = p } }
            }
            row(done: site?.lat != nil, icon: "location", title: "Observing site",
                detail: siteText, why: "Planet altitudes, the \"Highest\" planet and ADC prediction. Optional.") {
                Button(site?.lat != nil ? "Edit…" : "Set…") { app.openSettings("site") }
            }
            Text("Cameras: ZWO, Player One, ToupTek-family (ToupTek, Altair, Omegon, OGMA, StarShootG, Mallincam), QHY and SVBONY cameras are controlled directly in the Capture tab (for QHY and SVBONY the maker's driver is downloaded once, when the camera is first plugged in). With any other camera, record with its own software and start from the Night or Stack tab.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Get Started") { app.finishWelcome() }
                    .keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent)
            }
        }
        .padding(24)
        .frame(width: 560)
        .task {
            if eq.state == nil { await eq.load() }
            await loadSite()
        }
        .onChange(of: app.settingsRequest) { Task { await loadSite() } }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { _ in
            Task { await eq.load(); await loadSite() }   // back from Settings: refresh the ticks
        }
    }

    private func loadSite() async { site = try? await app.service.getJSON("api/site") }

    private var siteText: String {
        guard let s = site, let lat = s.lat, let lon = s.lon else { return "Not set" }
        return String(format: "%.3f°, %.3f°", lat, lon)
    }

    private func equipmentText(_ eq: EquipmentStore) -> String {
        guard let s = eq.state, s.configured == true else { return "Not set up yet" }
        if let o = s.optics[s.active] { return String(format: "%@ · f/%.1f · %.3f\"/px", s.active, o.fRatio, o.arcsecPerPx) }
        return s.active
    }

    @ViewBuilder
    private func row<B: View>(done: Bool, icon: String, title: String, detail: String, why: String,
                              @ViewBuilder button: () -> B) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: done ? "checkmark.circle.fill" : icon)
                .font(.title2).foregroundStyle(done ? Theme.astro : .secondary).frame(width: 28)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.headline)
                Text(detail).lineLimit(1).truncationMode(.middle)
                Text(why).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            button()
        }
    }
}
