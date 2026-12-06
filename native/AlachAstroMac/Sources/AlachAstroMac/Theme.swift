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
    static let astro = color(.init(dark: 0x8ED6FF, light: 0x0B6E9E))   // "Arctic" (2026-12-06; was teal)
    static let onAstro = color(.init(dark: 0x06283A, light: 0xFFFFFF))
    static let run = color(.init(dark: 0xFFA62B, light: 0xC77700))
    /// The photo's own black and the label ink used on it (same in both themes).
    static let plate = Color.black
    static let skyInk = Color(hex: 0xC9D1E6)
    /// On the black image plate the dark-theme accents read best in both appearances.
    static let astroOnPlate = Color(hex: 0x8ED6FF)
    static let runOnPlate = Color(hex: 0xFFA62B)

    static func color(_ p: Pair) -> Color {
        Color(nsColor: NSColor(name: nil) { app in
            let dark = app.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return NSColor(hex: dark ? p.dark : p.light)
        })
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

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
}

extension Color {
    init(hex: UInt32) { self.init(nsColor: NSColor(hex: hex)) }
}
