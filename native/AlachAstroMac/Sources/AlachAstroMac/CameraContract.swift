import Foundation

/// Phase 9a: what every camera driver must do, checked on each device a driver lists: the simulator and the
/// fake vendor SDKs (TestSupport/: DEROT_TOUPTEK_FAKE, _PLAYERONE_, _QHY_, _SVBONY_FAKE) in the self-test; real cameras only when
/// DEROT_CONTRACT_REAL=1, so a self-test never grabs someone's camera.
extension TabTests {
    static func cameraContract(_ app: AppModel, _ folder: String) async {
        let real = ProcessInfo.processInfo.environment["DEROT_CONTRACT_REAL"] == "1"
        if ProcessInfo.processInfo.environment["DEROT_CONTRACT_DOWNLOAD"] == "1" { await downloadContract() }
        for d in CameraRegistry.drivers {
            let err = d.load()
            if d.vendor != .simulator {
                check(err != nil || !d.sdkVersion.isEmpty, "contract \(d.vendor.rawValue): SDK loads with a version, or says why not (\(err ?? d.sdkVersion))")
                guard err == nil else { continue }
            }
            let cams = d.cameras().filter { real || $0.simulated || $0.id.contains(":Fake:") }
            if d.vendor == .simulator { check(cams.count == 2, "contract sim: two simulated cameras") }
            check(Set(cams.map(\.id)).count == cams.count && cams.allSatisfy { $0.vendor == d.vendor && $0.id.hasPrefix(d.vendor.rawValue + ":") },
                  "contract \(d.vendor.rawValue): unique ids with the vendor prefix")
            for info in cams { await deviceContract(info, d) }
        }
        settingsContract()
        errorContract()
        await toupTekContract()
        playerOneContract()
        downloadedSDKContract()
        await installerContract()
        await fakeCaptureContract(app, ToupTekSDK.cameras(), bayer: "GBRG")
        await fakeCaptureContract(app, PlayerOneSDK.cameras(), bayer: "GRBG")
        await fakeCaptureContract(app, QHYSDK.cameras(), bayer: "RGGB")
        await fakeCaptureContract(app, SVBonySDK.cameras(), bayer: "BGGR")
    }

    /// QHY and SVBONY (downloaded, not bundled): the fake SDKs' cameras are listed with what was read from them.
    private static func downloadedSDKContract() {
        let env = ProcessInfo.processInfo.environment
        if env["DEROT_QHY_FAKE"] != nil {
            let q = QHYSDK.cameras().first { $0.id.contains(":Fake:") }
            check(q?.bayer == "RGGB" && q?.pixelUm == 2.9 && q?.raw16 == true && q?.bins == [1, 2] && q?.bitDepth == 12,
                  "contract qhy fake: listed with RGGB, 2.9 µm, 16 bit, bins 1-2 read from the open camera (\(q?.name ?? "missing"))")
        }
        if env["DEROT_SVBONY_FAKE"] != nil {
            let v = SVBonySDK.cameras().first { $0.id.contains(":Fake:") }
            check(v?.bayer == "BGGR" && v?.pixelUm == 2.9 && v?.raw16 == true && v?.roiRule.width == 8 && v?.usb3 == true,
                  "contract svbony fake: listed with BGGR, 2.9 µm, RAW16, ROI width % 8 (\(v?.name ?? "missing"))")
        }
        let table = Set(CameraSDKDownloads.all.map(\.vendor))
        check(table == [.qhy, .svbony] && CameraSDKDownloads.all.allSatisfy { $0.url.hasPrefix("https://raw.githubusercontent.com/indilib/") && $0.sha256.count == 64 },
              "contract downloads: QHY and SVBONY SDKs pinned to indi-3rdparty with SHA-256")
        let missing = Set(CameraSDKInstaller.missing(usb: [0x1618, 0xF266]).map(\.vendor))
        let expect = Set([CameraVendor.qhy, .svbony].filter { CameraSDKInstaller.installedPath($0) == nil })
        check(CameraSDKInstaller.missing(usb: [0x03C3]).isEmpty && missing == expect,
              "contract downloads: a QHY / SVBONY camera on USB asks for its SDK only while it is not installed (\(missing.map(\.rawValue).sorted()))")
    }

    /// Opt-in (network, DEROT_CONTRACT_DOWNLOAD=1, best with an empty DEROT_CAMERA_SDK_DIR): downloads the real QHY
    /// and SVBONY SDKs from their pinned URLs before any driver loads, then checks the drivers load those copies.
    private static func downloadContract() async {
        for item in CameraSDKDownloads.all {
            let t0 = Date()
            var err = ""
            do { try await CameraSDKInstaller.install(item) } catch { err = error.localizedDescription }
            check(CameraSDKInstaller.installedPath(item.vendor) != nil,
                  "contract download: \(item.title) downloaded, checksum matched (\(String(format: "%.1f", Date().timeIntervalSince(t0))) s) \(err)")
        }
        check(QHYSDK.load() == nil && QHYSDK.path == CameraSDKInstaller.installedPath(.qhy) && QHYSDK.loaded.contains { $0.tag == "sdk" },
              "contract download: QHY driver loads the downloaded SDK \(QHYSDK.version)")
        check(SVBonySDK.load() == nil && SVBonySDK.path == CameraSDKInstaller.installedPath(.svbony) && SVBonySDK.loaded.contains { $0.tag == "sdk" },
              "contract download: SVBONY driver loads the downloaded SDK \(SVBonySDK.version)")
    }

    /// The installer keeps a download only when its SHA-256 matches; a changed file is dropped before loading.
    private static func installerContract() async {
        guard let fake = ProcessInfo.processInfo.environment["DEROT_SVBONY_FAKE"] else { return }
        let src = URL(fileURLWithPath: fake)
        guard let sha = CameraSDKInstaller.sha256(of: src) else { check(false, "contract installer: hash the fake SDK"); return }
        let good = CameraSDKDownloads.Item(vendor: .svbony, title: "test SDK", file: "libcontract-test.dylib", url: src.absoluteString,
                                           sha256: sha, bytes: 1, usbVendors: [])
        let bad = CameraSDKDownloads.Item(vendor: .svbony, title: "test SDK", file: "libcontract-test.dylib", url: src.absoluteString,
                                          sha256: String(repeating: "0", count: 64), bytes: 1, usbVendors: [])
        let dest = CameraSDKInstaller.destination(good)
        defer { try? FileManager.default.removeItem(at: dest) }
        let installed = (try? await CameraSDKInstaller.install(good, from: src)) != nil
            && CameraSDKInstaller.checked(dest, sha256: sha) == dest.path
        check(installed, "contract installer: a download with the pinned checksum is installed (\(dest.path))")
        try? FileManager.default.removeItem(at: dest)
        var refused = false
        do { try await CameraSDKInstaller.install(bad, from: src) } catch { refused = true }
        check(refused && !FileManager.default.fileExists(atPath: dest.path),
              "contract installer: a download with the wrong checksum is refused and nothing is installed")
        _ = try? await CameraSDKInstaller.install(good, from: src)
        if let h = try? FileHandle(forWritingTo: dest) { h.seekToEndOfFile(); h.write(Data([0])); try? h.close() }
        check(CameraSDKInstaller.checked(dest, sha256: sha) == nil && !FileManager.default.fileExists(atPath: dest.path),
              "contract installer: an installed SDK that changed is removed instead of loaded")
    }

    /// The Capture tab end to end on a fake vendor camera: registry -> driver -> controller -> preview.
    private static func fakeCaptureContract(_ app: AppModel, _ cameras: [CameraInfo], bayer: String) async {
        guard let fake = cameras.first(where: { $0.id.contains(":Fake:") }) else { return }
        let c = app.capture
        defer {
            UserDefaults.standard.removeObject(forKey: CameraSettings.storageKey(fake.settingsKey))
            UserDefaults.standard.removeObject(forKey: CapturePreset.storageKey(fake.settingsKey))
        }
        await c.refresh()
        await c.acquire("capture", camera: fake.id)
        await SelfTest.waitFor(15) { c.image != nil && c.stats.fps > 10 }
        check(c.isRunning && c.pixelSize == CGSize(width: 480, height: 480) && c.info?.bayer == bayer,
              "contract \(fake.vendor.rawValue) fake: Capture tab preview \(Int(c.pixelSize.width)) × \(Int(c.pixelSize.height)), \(c.info?.bayer ?? "?"), \(String(format: "%.0f", c.stats.fps)) fps \(c.error ?? "")")
        await c.release(all: true)
        c.selectedID = "sim:planet"
    }

    /// Player One: the real SDK (when present) and the fake load side by side; the fake camera's Bayer code 2 = GRBG.
    private static func playerOneContract() {
        if PlayerOneSDK.path != nil {
            check(PlayerOneSDK.loaded.contains { $0.tag == "sdk" }, "contract playerone: the Player One SDK loads (\(PlayerOneSDK.version))")
        }
        guard ProcessInfo.processInfo.environment["DEROT_PLAYERONE_FAKE"] != nil else { return }
        let fake = PlayerOneSDK.cameras().first { $0.id.contains(":Fake:") }
        check(fake?.bayer == "GRBG" && fake?.roiRule.width == 4 && fake?.raw16 == true,
              "contract playerone fake: listed with GRBG, ROI width % 4, RAW16 (\(fake?.name ?? "missing"))")
    }

    /// ToupTek family: every brand library present loads; on the fake SDK, the Bayer pattern and bit depth come
    /// from the opened camera and 16-bit frames are MSB-aligned like ZWO's (the fake sends LSB-aligned 12 bit).
    private static func toupTekContract() async {
        let present = ToupTekSDK.brands.filter { ToupTekSDK.path($0.lib) != nil }.map(\.brand)
        let loaded = Set(ToupTekSDK.loaded.map(\.brand.brand))
        check(present.allSatisfy(loaded.contains), "contract touptek: brand libraries load (\(present.count) present: \(present.joined(separator: ", ")))")
        guard let fake = ToupTekSDK.cameras().first(where: { $0.id.contains(":Fake:") }) else {
            if ProcessInfo.processInfo.environment["DEROT_TOUPTEK_FAKE"] != nil { check(false, "contract touptek: fake camera listed") }
            return
        }
        let r: (String?, Int, Int) = await Task.detached {
            let dev = ToupTekCamera(fake)
            defer { dev.close() }
            guard (try? dev.open()) != nil else { return (nil, 0, 0) }
            var s = CameraSettings(); s.width = 400; s.height = 400
            let roi = s.roi(for: dev.info)
            try? dev.setFormat(width: roi.w, height: roi.h, bin: 1, raw16: true)
            try? dev.setStart(x: roi.x, y: roi.y)
            try? dev.startVideo()
            let n = roi.w * roi.h
            let buf = UnsafeMutableRawPointer.allocate(byteCount: n * 2, alignment: 16)
            defer { buf.deallocate() }
            var peak = 0
            for _ in 0..<5 where (try? dev.read(into: buf, size: n * 2, waitMs: 500)) == true {
                let p = buf.assumingMemoryBound(to: UInt16.self)
                for i in 0..<n { peak = max(peak, Int(p[i])) }
            }
            dev.stopVideo()
            return (dev.info.bayer, dev.info.bitDepth, peak)
        }.value
        check(r.0 == "GBRG" && r.1 == 12, "contract touptek fake: Bayer \(r.0 ?? "?") and \(r.1) bit read from the camera")
        check(r.2 > 4096, "contract touptek fake: 16-bit frames MSB-aligned (peak \(r.2))")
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
