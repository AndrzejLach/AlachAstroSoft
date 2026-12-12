import AppKit
import CoreText
import SwiftUI

/// Alach design-system tokens (dark / light), see the CLAUDE.md decisions log (2026-11-28 UI).
/// Each colour resolves per appearance, so Liquid Glass and system light/dark just work.
enum Theme {
    struct Pair { let dark: UInt32; let light: UInt32 }

    static let bg = color(.init(dark: 0x121518, light: 0xF2F2F2))
    static let panel = color(.init(dark: 0x171B1F, light: 0xFAFAFA))
    static let ink = color(.init(dark: 0xE7EAEC, light: 0x1D2226))
    static let muted = color(.init(dark: 0x93A0A8, light: 0x5F6A72))
    static let line = color(.init(dark: 0x2A3036, light: 0xD9DCDE))
    static let chip = color(.init(dark: 0x232A30, light: 0xE6E8EA))
    static let sel = color(.init(dark: 0x3EE0D0, light: 0x008C8C))
    static let astro = color(astroPair)   // "Mars rust" (2026-12-06; was Arctic, before that teal)
    static let onAstro = color(.init(dark: 0x3D1206, light: 0xFFFFFF))
    /// "Needs a look": review, unsaved, warnings. A calm amber (ux-audit-2), well apart from the
    /// accent's rust and from the error red; light >= 4.5:1 on the panel.
    static let run = color(.init(dark: 0xE2B65C, light: 0x8A5A00))
    /// Ordinary controls (switches, checkboxes, sliders, segments, progress, toolbar toggles):
    /// neutral graphite, so the accent is left for the primary action, the selection and focus.
    static let control = color(controlPair)
    /// Errors and failures: red, never the accent's orange (rust vs amber were 1.31:1 apart).
    static let err = color(.init(dark: 0xFF6B6B, light: 0xC62828))
    /// The photo's own black and the label ink used on it (same in both themes).
    static let plate = Color.black
    static let skyInk = Color(hex: 0xC9D1E6)
    /// Geometry drawn on the photo (outlines, AP grid, crosses, CM/terminator): pale Arctic blue, which
    /// stands apart from warm planets and from the UI accent (ux-audit-2 P2; was the rust accent).
    static let astroOnPlate = Color(hex: 0x8ED6FF)
    static let runOnPlate = Color(hex: 0xE2B65C)

    static func color(_ p: Pair) -> Color {
        Color(nsColor: NSColor(name: nil) { app in
            let dark = app.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return NSColor(hex: dark ? p.dark : p.light)
        })
    }

    static let astroPair = Pair(dark: 0xFF7A59, light: 0xB83E1E)
    static let controlPair = Pair(dark: 0x8C979F, light: 0x5F6A72)

    /// The colour of AppKit-drawn controls (switches, checkboxes, segmented controls, sliders):
    /// they read `NSColor.controlAccentColor`, which SwiftUI's `.tint` does not reach and which an
    /// app sets with an asset-catalog AccentColor (needs Xcode's actool, not available to the
    /// build). So the class getter is exchanged for one returning Theme.control: neutral graphite,
    /// not the accent (ux-audit-2: the rust accent on every control was "very distracting"), and
    /// not the system blue the first audit removed.
    static func installAccent() {
        guard let a = class_getClassMethod(NSColor.self, #selector(getter: NSColor.controlAccentColor)),
              let b = class_getClassMethod(NSColor.self, #selector(getter: NSColor.derotAccent)) else { return }
        method_exchangeImplementations(a, b)
    }

    /// Geist (SIL OFL) from the app bundle or `native/AlachAstroMac/Resources/fonts`; falls back to SF.
    static func registerFonts() {
        var dirs: [URL] = []
        if let res = Bundle.main.resourceURL { dirs.append(res.appendingPathComponent("fonts")) }
        if let repo = (ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String) {
            dirs.append(URL(fileURLWithPath: repo).appendingPathComponent("native/AlachAstroMac/Resources/fonts"))
        }
        for d in dirs {
            let files = (try? FileManager.default.contentsOfDirectory(at: d, includingPropertiesForKeys: nil)) ?? []
            let ttfs = files.filter { $0.pathExtension.lowercased() == "ttf" }
            if !ttfs.isEmpty {
                CTFontManagerRegisterFontURLs(ttfs as CFArray, .process, true, nil)
                return
            }
        }
    }

    static var hasGeist: Bool { NSFont(name: "Geist-Regular", size: 12) ?? NSFont(name: "Geist", size: 12) != nil }

    /// Brand font for headings and numbers; native controls keep SF.
    static func brand(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        hasGeist ? .custom("Geist", size: size).weight(weight) : .system(size: size, weight: weight)
    }
}

/// The accent, for the one primary action of a view (prominent buttons) only. Everything else
/// takes `controlTint()`, set at each tab's root.
extension View {
    func alachTint() -> some View { tint(Theme.astro) }
    /// Neutral tint for ordinary controls and toolbar toggles: without a tint SwiftUI draws
    /// toolbar items in system blue (the controlAccentColor swap does not reach them).
    func controlTint() -> some View { tint(Theme.control) }
}

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
}

extension Color {
    init(hex: UInt32) { self.init(nsColor: NSColor(hex: hex)) }
}

extension NSColor {
    /// Theme.control as an NSColor (dynamic: dark / light); swapped in for controlAccentColor.
    @objc class var derotAccent: NSColor {
        NSColor(name: "derotAccent") { app in
            NSColor(hex: app.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? Theme.controlPair.dark : Theme.controlPair.light)
        }
    }
}

/// Dev build (build_app.sh, bundle id ...dev) or a user's build: developer hints only in the first.
enum BuildInfo {
    static let isDev = (Bundle.main.bundleIdentifier ?? "").hasSuffix(".dev")

    /// A camera maker's driver library that is not in this build.
    static func missingDriver(_ brand: String, fetch: String) -> String {
        isDev ? "\(brand) driver not fetched (dev: uv run python scripts/camera_sdks.py fetch \(fetch))"
              : "\(brand) cameras are not supported by this build"
    }
}
