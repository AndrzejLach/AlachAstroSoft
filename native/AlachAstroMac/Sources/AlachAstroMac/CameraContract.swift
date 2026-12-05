import Foundation

/// Phase 9a: what every camera driver must do, checked on each device a driver lists (the simulator in the
/// self-test; real cameras only when DEROT_CONTRACT_REAL=1, so a self-test never grabs someone's camera).
/// New drivers (ToupTek, Player One, QHY, SVBONY) run the same checks, first against a fake SDK.
extension TabTests {
    static func cameraContract(_ app: AppModel, _ folder: String) async {
        let real = ProcessInfo.processInfo.environment["DEROT_CONTRACT_REAL"] == "1"
        for d in CameraRegistry.drivers {
            let err = d.load()
            if d.vendor != .simulator {
                check(err != nil || !d.sdkVersion.isEmpty, "contract \(d.vendor.rawValue): SDK loads with a version, or says why not (\(err ?? d.sdkVersion))")
                guard real, err == nil else { continue }
            }
            let cams = d.cameras()
            if d.vendor == .simulator { check(cams.count == 2, "contract sim: two simulated cameras") }
            check(Set(cams.map(\.id)).count == cams.count && cams.allSatisfy { $0.vendor == d.vendor && $0.id.hasPrefix(d.vendor.rawValue + ":") },
                  "contract \(d.vendor.rawValue): unique ids with the vendor prefix")
            for info in cams { await deviceContract(info, d) }
        }
        settingsContract()
        errorContract()
    }

    private static func deviceContract(_ info: CameraInfo, _ d: any CameraDriver) async {
        let tag = "contract \(info.id)"
        check(!info.model.isEmpty && info.maxWidth >= 64 && info.maxHeight >= 64 && info.pixelUm > 0 && info.bins.contains(1),
              "\(tag): info (\(info.model), \(info.maxWidth) × \(info.maxHeight), \(info.pixelUm) µm, bins \(info.bins))")
        // ROI rules for awkward requests: odd sizes, too big, too small, centres at the corners
        var roiOK = true
        for (w, h, cx, cy) in [(481, 333, 0.5, 0.5), (100_000, 100_000, 0.5, 0.5), (3, 3, 0.0, 0.0), (500, 500, 1.0, 1.0), (640, 480, 0.03, 0.97)] {
            for bin in info.bins {
                var s = CameraSettings(); s.width = w; s.height = h; s.bin = bin; s.centerX = cx; s.centerY = cy
                let r = s.roi(for: info), rr = info.roiRule, sw = info.maxWidth / bin, sh = info.maxHeight / bin
                roiOK = roiOK && r.w % rr.width == 0 && r.h % rr.height == 0 && r.x % rr.x == 0 && r.y % rr.y == 0
                    && r.x >= 0 && r.y >= 0 && r.x + r.w <= sw && r.y + r.h <= sh && r.w >= min(rr.minSize, sw) && r.h >= min(rr.minSize, sh)
            }
        }
        check(roiOK, "\(tag): ROI follows the camera's alignment and stays on the sensor")

        let result: String? = await Task.detached { () -> String? in
            let dev = d.device(info)
            do {
                let ranges = try dev.open()
                defer { dev.close() }
                guard let e = ranges[.exposure], let g = ranges[.gain] else { return "no exposure / gain control" }
                if let bad = ranges.first(where: { !($0.value.min <= $0.value.def && $0.value.def <= $0.value.max) }) {
                    return "range \(bad.key) min \(bad.value.min) def \(bad.value.def) max \(bad.value.max)"
                }
                try dev.setControl(.exposure, e.clamp(5000))
                try dev.setControl(.gain, g.def)
                for raw16 in info.raw16 ? [false, true] : [false] {
                    var s = CameraSettings(); s.width = 320; s.height = 240
                    let r = s.roi(for: info)
                    try dev.setFormat(width: r.w, height: r.h, bin: 1, raw16: raw16)
                    try dev.setStart(x: r.x, y: r.y)
                    try dev.startVideo()
                    let size = r.w * r.h * (raw16 ? 2 : 1)
                    let buf = UnsafeMutableRawPointer.allocate(byteCount: size, alignment: 16)
                    defer { buf.deallocate() }
                    var got = 0, lit = false
                    let end = Date().addingTimeInterval(5)
                    while got < 20 && Date() < end {
                        memset(buf, 0, size)
                        if try dev.read(into: buf, size: size, waitMs: 500) {
                            got += 1
                            let p = buf.assumingMemoryBound(to: UInt8.self)
                            lit = lit || (0..<size).contains { p[$0] != 0 }
                        }
                    }
                    dev.stopVideo()
                    if got < 20 { return "\(got)/20 frames in 5 s (\(raw16 ? "RAW16" : "RAW8"))" }
                    if !lit { return "frames are all zero (\(raw16 ? "RAW16" : "RAW8"))" }
                }
                if let t = dev.temperature(), !(-60...90).contains(t) { return "temperature \(t) °C" }
                return nil
            } catch {
                return "error: \(error.localizedDescription)"
            }
        }.value
        check(result == nil, "\(tag): open, controls, 20 frames per format, stop, close" + (result.map { " — \($0)" } ?? ""))
        // the camera can be opened again after close
        let again: Bool = await Task.detached { let dev = d.device(info); defer { dev.close() }; return (try? dev.open()) != nil }.value
        check(again, "\(tag): opens again after close")
    }

    /// Settings and presets are kept per camera model; vendors without settings from before 9a start at defaults.
    private static func settingsContract() {
        let model = "contract-\(UUID().uuidString.prefix(8))"
        let qhy = CameraInfo(id: "qhy:test", vendor: .qhy, model: model, name: "QHY test", maxWidth: 1920, maxHeight: 1080,
                             bayer: nil, pixelUm: 2.9, bitDepth: 12, bins: [1], usb3: true, raw16: true)
        let zwo = CameraInfo(id: "zwo:test", vendor: .zwo, model: model, name: "ZWO test", maxWidth: 1920, maxHeight: 1080,
                             bayer: "RGGB", pixelUm: 2.9, bitDepth: 12, bins: [1], usb3: true, raw16: true)
        defer {
            for k in [qhy.settingsKey, zwo.settingsKey] {
                UserDefaults.standard.removeObject(forKey: CameraSettings.storageKey(k))
                UserDefaults.standard.removeObject(forKey: CapturePreset.storageKey(k))
            }
        }
        check(CameraSettings.load(for: qhy) == CameraSettings() && CapturePreset.load(for: qhy).isEmpty,
              "contract settings: a new vendor's camera starts from defaults")
        var s = CameraSettings(); s.gain = 4321
        s.save(for: qhy.settingsKey)
        check(CameraSettings.load(for: qhy).gain == 4321 && CameraSettings.load(for: zwo).gain != 4321,
              "contract settings: kept per vendor + model")
    }

    private static func errorContract() {
        func kind(_ code: Int32) -> CameraError.Kind? {
            do { try ZWOSDK.check(code, "x"); return nil } catch let e as CameraError { return e.kind } catch { return nil }
        }
        check(kind(0) == nil && kind(11) == .timeout && kind(5) == .disconnected && kind(2) == .notFound && kind(16) == .sdk,
              "contract errors: ZWO codes map to vendor-neutral kinds")
    }
}
