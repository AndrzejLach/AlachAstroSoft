import Foundation

/// Phase 8b: streams camera frames into a SER v3 file (Lucam Recorder format): 178-byte header,
/// raw frames, then one little-endian int64 UTC timestamp per frame (.NET ticks). Frames are copied
/// into a fixed pool on the capture thread and written on the recorder's own queue; when the pool is
/// full the frame is counted as dropped, never queued without bound. Ingest reads the per-frame
/// times first (core/io/video.py), so no other time source is needed.

/// What the person asked to record.
struct RecordingRequest: Sendable {
    var target: String            // "Saturn"
    var root: URL                 // ~/ASICAP
    var limitFrames: Int?         // stop after this many frames
    var limitSeconds: Double?     // or after this long
    var setup: String = ""        // equipment setup name (SER Instrument / Telescope come from it)
    var instrument: String = ""
    var telescope: String = ""
    var arcsecPerPx: Double?
}

/// Live numbers while recording, and the result afterwards.
struct RecordingStats: Sendable, Equatable {
    var path = ""
    var frames = 0
    var dropped = 0               // pool full (disk too slow)
    var seconds = 0.0
    var limitFrames: Int?
    var limitSeconds: Double?
    var bytes: Int64 = 0
    var finished = false
    var error: String?
    var progress: Double? {
        if let n = limitFrames, n > 0 { return min(1, Double(frames) / Double(n)) }
        if let s = limitSeconds, s > 0 { return min(1, seconds / s) }
        return nil
    }
    var mbPerSecond: Double { seconds > 0 ? Double(bytes) / 1e6 / seconds : 0 }
    var fpsEstimate: Double { seconds > 0 ? Double(frames) / seconds : 0 }
}

/// .NET ticks (100 ns since 0001-01-01 UTC) of a date.
func serTicks(_ d: Date) -> Int64 {
    Int64(((d.timeIntervalSince1970 + 62_135_596_800) * 1e7).rounded())
}

/// ASICap-style UT stamp of the capture start: YYYY-MM-DD-HHMM_T (T = tenths of a minute).
func utStamp(_ d: Date) -> (day: String, stamp: String) {
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = TimeZone(identifier: "UTC")!
    let c = cal.dateComponents([.year, .month, .day, .hour, .minute, .second], from: d)
    let day = String(format: "%04d-%02d-%02d", c.year!, c.month!, c.day!)
    return (day, day + String(format: "-%02d%02d_%d", c.hour!, c.minute!, c.second! / 6))
}

/// <root>/<Planet>/<YYYY-MM-DD>Z/<YYYY-MM-DD-HHMM_T>-<Planet>.ser, with _2, _3 ... if taken.
func capturePath(root: URL, target: String, start: Date) -> URL {
    let (day, stamp) = utStamp(start)
    let dir = root.appendingPathComponent(target).appendingPathComponent(day + "Z")
    var url = dir.appendingPathComponent("\(stamp)-\(target).ser")
    var k = 2
    while FileManager.default.fileExists(atPath: url.path) {
        url = dir.appendingPathComponent("\(stamp)-\(target)_\(k).ser"); k += 1
    }
    return url
}

final class SerRecorder: @unchecked Sendable {
    let url: URL
    let width: Int
    let height: Int
    let raw16: Bool
    let frameBytes: Int
    let started: Date
    private let request: RecordingRequest
    private let colorID: Int32
    private let fd: Int32
    private let queue = DispatchQueue(label: "pl.alach.capture.recorder", qos: .userInitiated)
    private let group = DispatchGroup()
    private let lock = NSLock()
    private var free: [UnsafeMutableRawPointer]
    private let all: [UnsafeMutableRawPointer]
    private var times: [Int64] = []
    private var stats: RecordingStats
    private var accepting = true
    private var writeError: String?

    /// Opens the file and writes a placeholder header. `bayer` nil = mono.
    init(request: RecordingRequest, width: Int, height: Int, raw16: Bool, bayer: String?, start: Date = Date()) throws {
        self.request = request
        self.width = width; self.height = height; self.raw16 = raw16
        frameBytes = width * height * (raw16 ? 2 : 1)
        started = start
        colorID = switch bayer {
        case "RGGB": 8
        case "GRBG": 9
        case "GBRG": 10
        case "BGGR": 11
        default: 0
        }
        url = capturePath(root: request.root, target: request.target, start: start)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL, 0o644)
        guard fd >= 0 else { throw CameraError(message: "Cannot create \(url.path): \(String(cString: strerror(errno)))") }
        // ~256 MB of buffers (8...256 frames): a few seconds of slack for the disk at any frame size
        let bytes = frameBytes
        let count = max(8, min(256, (256 << 20) / max(bytes, 1)))
        all = (0..<count).map { _ in UnsafeMutableRawPointer.allocate(byteCount: bytes, alignment: 64) }
        free = all
        stats = RecordingStats(path: url.path, limitFrames: request.limitFrames, limitSeconds: request.limitSeconds)
        times.reserveCapacity(request.limitFrames ?? 20_000)
        var header = [UInt8](repeating: 0, count: 178)
        _ = header.withUnsafeMutableBytes { Darwin.write(fd, $0.baseAddress, 178) }
    }

    deinit { for p in all { p.deallocate() } }

    var snapshot: RecordingStats { lock.withLock { stats } }

    /// Capture thread: copy one frame in (timed at the middle of its exposure). False once the limit
    /// is reached or the recorder stopped: the caller then calls `finish`.
    func add(_ src: UnsafeRawPointer, time: Date) -> Bool {
        let buf: UnsafeMutableRawPointer? = lock.withLock {
            guard accepting else { return nil }
            stats.seconds = time.timeIntervalSince(started)
            if let n = request.limitFrames, stats.frames + stats.dropped >= n { accepting = false; return nil }
            if let s = request.limitSeconds, stats.seconds >= s { accepting = false; return nil }
            guard let b = free.popLast() else { stats.dropped += 1; return nil }
            stats.frames += 1
            times.append(serTicks(time))
            return b
        }
        guard let buf else { return lock.withLock { accepting } }
        buf.copyMemory(from: src, byteCount: frameBytes)
        group.enter()
        let slot = PoolSlot(ptr: buf)
        queue.async { [self] in
            let buf = slot.ptr
            defer { lock.withLock { free.append(buf) }; group.leave() }
            if lock.withLock({ writeError }) != nil { return }
            var off = 0
            while off < frameBytes {
                let n = Darwin.write(fd, buf + off, frameBytes - off)
                if n <= 0 {
                    let msg = "Writing \(url.lastPathComponent) failed: \(String(cString: strerror(errno)))"
                    lock.withLock { writeError = msg; accepting = false }
                    return
                }
                off += n
            }
            lock.withLock { stats.bytes += Int64(frameBytes) }
        }
        return true
    }

    /// Waits for the queue, writes the timestamps and the final header, closes the file.
    func finish(meta: [String: Any]) -> RecordingStats {
        lock.withLock { accepting = false }
        group.wait()
        var (frames, ticks, err) = lock.withLock { (stats.frames, times, writeError) }
        if err == nil {
            let written = lock.withLock { Int(stats.bytes) / max(frameBytes, 1) }
            frames = min(frames, written)
            ticks = Array(ticks.prefix(frames))
            let ok = ticks.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) } == ticks.count * 8
            if !ok { err = "Writing the timestamps failed" }
            var h = Data()
            func i32(_ v: Int32) { withUnsafeBytes(of: v.littleEndian) { h.append(contentsOf: $0) } }
            func i64(_ v: Int64) { withUnsafeBytes(of: v.littleEndian) { h.append(contentsOf: $0) } }
            func str(_ s: String) { var b = Array(s.utf8.prefix(40)); b += [UInt8](repeating: 0, count: 40 - b.count); h.append(contentsOf: b) }
            h.append(contentsOf: Array("LUCAM-RECORDER".utf8))
            i32(0); i32(colorID); i32(0)   // LuID, ColorID, LittleEndian (0 = little-endian, as most programs write)
            i32(Int32(width)); i32(Int32(height)); i32(raw16 ? 16 : 8); i32(Int32(frames))
            str(""); str(request.instrument); str(request.telescope)   // Observer left for the person
            let utc = ticks.first ?? serTicks(started)
            i64(utc + Int64(TimeZone.current.secondsFromGMT(for: started)) * 10_000_000)
            i64(utc)
            if lseek(fd, 0, SEEK_SET) != 0 || h.withUnsafeBytes({ Darwin.write(fd, $0.baseAddress, 178) }) != 178 {
                err = err ?? "Writing the SER header failed"
            }
        }
        close(fd)
        lock.withLock {
            stats.frames = frames
            stats.finished = true
            stats.error = err
        }
        var side = meta
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let first = ticks.first.map { Date(timeIntervalSince1970: Double($0) / 1e7 - 62_135_596_800) } ?? started
        let last = ticks.last.map { Date(timeIntervalSince1970: Double($0) / 1e7 - 62_135_596_800) } ?? started
        let s = snapshot
        side["file"] = url.lastPathComponent
        side["target"] = request.target
        side["start_utc"] = iso.string(from: first)
        side["end_utc"] = iso.string(from: last)
        side["frames"] = s.frames
        side["dropped_frames"] = s.dropped
        side["seconds"] = (s.seconds * 1000).rounded() / 1000
        side["fps"] = s.seconds > 0 ? (Double(max(s.frames - 1, 0)) / max(last.timeIntervalSince(first), 1e-6) * 10).rounded() / 10 : 0
        side["width"] = width; side["height"] = height; side["bit_depth"] = raw16 ? 16 : 8
        side["timestamps"] = "SER trailer, UTC at mid-exposure (frame arrival minus half the exposure)"
        if !request.setup.isEmpty { side["setup"] = request.setup }
        if let a = request.arcsecPerPx { side["arcsec_per_px"] = (a * 10_000).rounded() / 10_000 }
        if let e = err { side["error"] = e }
        if let d = try? JSONSerialization.data(withJSONObject: side, options: [.prettyPrinted, .sortedKeys]) {
            try? d.write(to: url.appendingPathExtension("capture.json"))
        }
        return snapshot
    }
}

/// A pooled frame buffer handed to the writer queue (owned by one side at a time).
private struct PoolSlot: @unchecked Sendable { let ptr: UnsafeMutableRawPointer }
