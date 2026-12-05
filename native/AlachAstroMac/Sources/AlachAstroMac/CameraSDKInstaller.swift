import CryptoKit
import Darwin
import Foundation
import IOKit

/// Phases 9e / 9f: QHY and SVBONY publish no redistribution terms, so their SDKs are not bundled. When one of
/// their cameras shows up on USB the app downloads the vendor's own library for the user, from the pinned
/// indi-3rdparty URL in CameraSDKDownloads.swift (generated from scripts/camera_sdks.py), checks its SHA-256
/// and keeps it in Application Support. The check is repeated before every load.
enum CameraSDKInstaller {
    /// ~/Library/Application Support/AlachAstroSoft/CameraSDKs/<vendor>/ ($DEROT_CAMERA_SDK_DIR overrides;
    /// follows $HOME like the service, so the clean-environment self-test starts without any).
    static var root: URL {
        let env = ProcessInfo.processInfo.environment
        if let d = env["DEROT_CAMERA_SDK_DIR"] { return URL(fileURLWithPath: (d as NSString).expandingTildeInPath) }
        return URL(fileURLWithPath: env["HOME"] ?? NSHomeDirectory())
            .appendingPathComponent("Library/Application Support/AlachAstroSoft/CameraSDKs")
    }

    static func item(_ vendor: CameraVendor) -> CameraSDKDownloads.Item? { CameraSDKDownloads.all.first { $0.vendor == vendor } }

    static func destination(_ item: CameraSDKDownloads.Item) -> URL {
        root.appendingPathComponent(item.vendor.rawValue).appendingPathComponent(item.file)
    }

    nonisolated(unsafe) private static var verified: [String: (Int, Date)] = [:]
    private static let lock = NSLock()

    /// The installed library when present and still matching its pinned SHA-256 (a changed file is removed).
    static func installedPath(_ vendor: CameraVendor) -> String? {
        guard let item = item(vendor) else { return nil }
        return checked(destination(item), sha256: item.sha256)
    }

    static func checked(_ url: URL, sha256: String) -> String? {
        let p = url.path
        guard let a = try? FileManager.default.attributesOfItem(atPath: p),
              let size = (a[.size] as? NSNumber)?.intValue, let mtime = a[.modificationDate] as? Date else { return nil }
        if lock.withLock({ verified[p].map { $0 == (size, mtime) } ?? false }) { return p }
        guard Self.sha256(of: url) == sha256 else {
            try? FileManager.default.removeItem(at: url)
            return nil
        }
        lock.withLock { verified[p] = (size, mtime) }
        return p
    }

    static func sha256(of url: URL) -> String? {
        guard let h = FileHandle(forReadingAtPath: url.path) else { return nil }
        defer { try? h.close() }
        var hasher = SHA256()
        while let chunk = try? h.read(upToCount: 4 << 20), !chunk.isEmpty { hasher.update(data: chunk) }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// Downloads (or copies a file: URL, for the self-test) and installs after the SHA-256 matches.
    @discardableResult
    static func install(_ item: CameraSDKDownloads.Item, from source: URL? = nil) async throws -> URL {
        guard let url = source ?? URL(string: item.url) else { throw CameraError(message: "Bad SDK address \(item.url)") }
        let tmp: URL
        if url.isFileURL {
            tmp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try FileManager.default.copyItem(at: url, to: tmp)
        } else {
            let (file, response) = try await URLSession.shared.download(from: url)
            if let http = response as? HTTPURLResponse, http.statusCode != 200 {
                try? FileManager.default.removeItem(at: file)
                throw CameraError(message: "\(item.title): download failed (HTTP \(http.statusCode))")
            }
            tmp = file
        }
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard let got = sha256(of: tmp), got == item.sha256 else {
            throw CameraError(message: "\(item.title): the download does not match its pinned checksum; nothing installed")
        }
        let dest = destination(item)
        try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? FileManager.default.removeItem(at: dest)
        try FileManager.default.moveItem(at: tmp, to: dest)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: dest.path)
        return dest
    }

    /// USB vendor ids of the devices plugged in now (IOKit, no SDK needed).
    static func usbVendors() -> Set<Int> {
        var out = Set<Int>()
        var it: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOUSBHostDevice"), &it) == KERN_SUCCESS else { return out }
        defer { IOObjectRelease(it) }
        while true {
            let s = IOIteratorNext(it)
            if s == 0 { break }
            if let v = IORegistryEntryCreateCFProperty(s, "idVendor" as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue() as? Int {
                out.insert(v)
            }
            IOObjectRelease(s)
        }
        return out
    }

    /// Downloadable SDKs whose camera is plugged in but which are not installed yet.
    static func missing(usb: Set<Int> = usbVendors()) -> [CameraSDKDownloads.Item] {
        CameraSDKDownloads.all.filter { !Set($0.usbVendors).isDisjoint(with: usb) && installedPath($0.vendor) == nil }
    }

    /// The downloaded SDKs link `@rpath/libusb-1.0.0.dylib` without an rpath: loading the app's libusb first
    /// (global) lets dyld resolve it by install name. nil when loaded.
    @discardableResult static func preloadLibusb() -> String? {
        var c: [String] = []
        if let fw = Bundle.main.privateFrameworksPath { c.append(fw + "/libusb-1.0.0.dylib") }
        if let repo = ProcessInfo.processInfo.environment["DEROT_REPO"]
            ?? Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String {
            c += ["zwo", "playerone", "qhy", "svbony"].map { repo + "/native/vendor/\($0)/libusb-1.0.0.dylib" }
        }
        guard let p = c.first(where: { FileManager.default.fileExists(atPath: $0) }) else { return "libusb not found in the app" }
        return dlopen(p, RTLD_NOW | RTLD_GLOBAL) == nil ? String(cString: dlerror()) : nil
    }
}
