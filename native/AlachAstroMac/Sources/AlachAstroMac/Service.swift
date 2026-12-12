import AppKit
import Foundation

/// Talks to `derot serve` (the Python core) over localhost HTTP.
///
/// Resolution order for the service:
/// 1. `DEROT_SERVICE_URL` + `DEROT_SERVICE_TOKEN` (attach to a running service),
/// 2. an embedded PyInstaller build at `Contents/Resources/derot-service/derot-service`,
/// 3. development: `uv run --project <repo> derot serve` (repo from `DEROT_REPO` or Info.plist `DerotRepo`).
/// The child prints one JSON handshake line `{"url": ..., "token": ...}` on stdout and exits
/// when its stdin (held open by this app) closes.
actor DerotService {
    struct Handshake: Decodable { let url: String; let token: String }

    private var base: URL?
    private var token = ""
    private var process: Process?
    private let stdinPipe = Pipe()

    private var starting: Task<Void, Error>?

    /// Start (or attach to) the service once; concurrent callers share the same launch
    /// (the actor is re-entrant across the handshake await).
    func start() async throws {
        if base != nil { return }
        if let t = starting { return try await t.value }
        let t = Task { try await launch() }
        starting = t
        do { try await t.value } catch { starting = nil; throw error }
    }

    private func launch() async throws {
        let env = ProcessInfo.processInfo.environment
        if let u = env["DEROT_SERVICE_URL"], let url = URL(string: u) {
            base = url
            token = env["DEROT_SERVICE_TOKEN"] ?? ""
            return
        }
        let p = Process()
        if let embedded = Bundle.main.resourceURL?.appendingPathComponent("derot-service/derot-service"),
           FileManager.default.isExecutableFile(atPath: embedded.path) {
            p.executableURL = embedded
            p.arguments = ["serve", "--parent-stdin"]
        } else {
            let repo = env["DEROT_REPO"]
                ?? (Bundle.main.object(forInfoDictionaryKey: "DerotRepo") as? String) ?? "."
            let uv = ["/opt/homebrew/bin/uv", "/usr/local/bin/uv",
                      NSHomeDirectory() + "/.local/bin/uv", NSHomeDirectory() + "/.cargo/bin/uv"]
                .first { FileManager.default.isExecutableFile(atPath: $0) } ?? "/usr/bin/env"
            p.executableURL = URL(fileURLWithPath: uv)
            p.arguments = (uv == "/usr/bin/env" ? ["uv"] : [])
                + ["run", "--project", repo, "derot", "serve", "--parent-stdin"]
        }
        let out = Pipe()
        p.standardOutput = out
        p.standardInput = stdinPipe  // held open; closes when this app exits, even on a crash
        p.standardError = FileHandle.standardError
        try p.run()
        process = p
        let line = try await Self.firstLine(out.fileHandleForReading)
        let hs = try JSONDecoder().decode(Handshake.self, from: Data(line.utf8))
        base = URL(string: hs.url)
        token = hs.token
    }

    nonisolated func stop() { try? stdinPipe.fileHandleForWriting.close() }

    private static func firstLine(_ h: FileHandle) async throws -> String {
        var buf = Data()
        for try await byte in h.bytes {
            if byte == UInt8(ascii: "\n") { break }
            buf.append(byte)
        }
        guard let s = String(data: buf, encoding: .utf8), !s.isEmpty else {
            throw URLError(.cannotConnectToHost)
        }
        return s
    }

    // MARK: transport

    private func request(_ method: String, _ path: String, query: [String: String] = [:],
                         body: JSONValue? = nil) async throws -> URLRequest {
        try await start()
        guard let base else { throw URLError(.badURL) }
        var c = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty {
            c.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
            // URLComponents leaves "+" as is, and the service (parse_qs) reads it as a space
            c.percentEncodedQuery = c.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        var req = URLRequest(url: c.url!)
        req.httpMethod = method
        req.setValue(token, forHTTPHeaderField: "X-Derot-Token")
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONEncoder().encode(body)
        }
        return req
    }

    private func send(_ method: String, _ path: String, query: [String: String] = [:],
                      body: JSONValue? = nil) async throws -> Data {
        let req = try await request(method, path, query: query, body: body)
        let (data, resp) = try await URLSession.shared.data(for: req)
        if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            var msg = String(data: data, encoding: .utf8) ?? "HTTP \(http.statusCode)"
            if let o = try? JSONDecoder().decode([String: String].self, from: data), let e = o["error"] { msg = e }
            throw NSError(domain: "derot", code: http.statusCode, userInfo: [NSLocalizedDescriptionKey: msg])
        }
        return data
    }

    private static var snake: JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private struct RawEvent: Decodable { let result: JSONValue? }
    private struct PayloadDTO: Decodable { let measurement: MeasurementInfo?; let overlay: Overlay? }
    private struct SidecarDTO: Decodable { let sidecar: JSONValue? }

    /// Typed fields with snake-case conversion; the sidecar verbatim (no key conversion).
    private static func payload(_ data: Data) throws -> Payload {
        let p = try snake.decode(PayloadDTO.self, from: data)
        let s = try JSONDecoder().decode(SidecarDTO.self, from: data)
        return Payload(measurement: p.measurement, overlay: p.overlay, sidecar: s.sidecar)
    }

    // MARK: generic helpers (for the other tabs)

    func getJSON<T: Decodable>(_ path: String, _ query: [String: String] = [:], snake: Bool = true) async throws -> T {
        let data = try await send("GET", path, query: query)
        return try (snake ? Self.snake : JSONDecoder()).decode(T.self, from: data)
    }

    func postJSON<T: Decodable>(_ path: String, _ body: [String: JSONValue], method: String = "POST",
                                snake: Bool = true) async throws -> T {
        let data = try await send(method, path, body: .object(body))
        return try (snake ? Self.snake : JSONDecoder()).decode(T.self, from: data)
    }

    func getData(_ path: String, _ query: [String: String] = [:]) async throws -> Data {
        try await send("GET", path, query: query)
    }

    func postData(_ path: String, _ body: [String: JSONValue]) async throws -> Data {
        try await send("POST", path, body: .object(body))
    }

    /// Start a job and follow it to the end, updating `state` from its events.
    func runJob(_ kind: String, params: [String: JSONValue], into state: JobState,
                onEvent: (@MainActor (JobEvent) -> Void)? = nil) async throws {
        let info = try await startJob(kind, params: params)
        await MainActor.run { state.id = info.id; JobCenter.shared.started(state) }
        defer { Task { @MainActor in if state.finished == nil { state.finished = "error" }; JobCenter.shared.finished(state) } }
        for try await ev in try await events(info.id) {
            await MainActor.run {
                if let t = ev.text { state.text = t }
                if let f = ev.fraction { state.fraction = f }
                if ev.terminal { state.finished = ev.kind; state.raw = ev.rawResult }
                onEvent?(ev)
            }
        }
    }

    // MARK: API

    func session(_ folder: String) async throws -> SessionInfo {
        try Self.snake.decode(SessionInfo.self, from: await send("GET", "api/session", query: ["folder": folder]))
    }

    func frame(_ path: String) async throws -> FrameDetail {
        struct DTO: Decodable { let path: String; let name: String; let width: Int; let height: Int; let dtype: String }
        let data = try await send("GET", "api/frame", query: ["path": path])
        let d = try Self.snake.decode(DTO.self, from: data)
        return FrameDetail(path: d.path, name: d.name, width: d.width, height: d.height, dtype: d.dtype,
                           payload: try Self.payload(data))
    }

    func preview(_ path: String, moons: Bool, edges: Bool = false) async throws -> Data {
        try await send("GET", "api/preview", query: ["path": path, "moons": moons ? "1" : "0", "edges": edges ? "1" : "0"])
    }

    func outline(base: JSONValue, edits: Outline) async throws -> Payload {
        try Self.payload(await send("POST", "api/outline", body: .object(["base": base, "edits": edits.edits])))
    }

    func save(path: String, base: JSONValue, edits: Outline) async throws -> (FrameRow, Payload) {
        struct Row: Decodable { let row: FrameRow }
        let data = try await send("PUT", "api/measurement",
                                  body: .object(["path": .string(path), "base": base, "edits": edits.edits]))
        return (try Self.snake.decode(Row.self, from: data).row, try Self.payload(data))
    }

    func autofit(path: String, hint: Outline?) async throws -> Payload {
        var body: [String: JSONValue] = ["path": .string(path)]
        if let h = hint { body["hint"] = .object(["mirrored": .bool(h.mirrored), "rotation_deg": .number(h.rotationDeg)]) }
        return try Self.payload(await send("POST", "api/autofit", body: .object(body)))
    }

    func startJob(_ kind: String, params: [String: JSONValue]) async throws -> JobInfo {
        try Self.snake.decode(JobInfo.self, from: await send("POST", "api/jobs",
            body: .object(["kind": .string(kind), "params": .object(params)])))
    }

    func cancelJob(_ id: String) async throws {
        _ = try await send("DELETE", "api/jobs/\(id)")
    }

    /// Server-Sent Events of a job, until its terminal event.
    func events(_ id: String) async throws -> AsyncThrowingStream<JobEvent, Error> {
        var req = try await request("GET", "api/jobs/\(id)/events")
        req.timeoutInterval = 3600
        let (bytes, _) = try await URLSession.shared.bytes(for: req)
        let decoder = Self.snake
        return AsyncThrowingStream { cont in
            let task = Task {
                do {
                    for try await line in bytes.lines where line.hasPrefix("data: ") {
                        let data = Data(line.dropFirst(6).utf8)
                        var ev = try decoder.decode(JobEvent.self, from: data)
                        ev.rawResult = (try? JSONDecoder().decode(RawEvent.self, from: data))?.result
                        ev.raw = try? JSONDecoder().decode(JSONValue.self, from: data)
                        cont.yield(ev)
                        if ev.terminal { break }
                    }
                    cont.finish()
                } catch { cont.finish(throwing: error) }
            }
            cont.onTermination = { _ in task.cancel() }
        }
    }
}
