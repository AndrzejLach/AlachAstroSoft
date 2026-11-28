import AppKit
import Foundation

/// Talks to `derot serve` (the Python core) over localhost HTTP.
///
/// Resolution order for the service:
/// 1. `DEROT_SERVICE_URL` + `DEROT_SERVICE_TOKEN` (attach to a running service),
/// 2. an embedded PyInstaller build at `Contents/Resources/derot-service/derot-service`,
/// 3. development: `uv run --project <repo> derot serve` (repo from `DEROT_REPO` or Info.plist `DerotRepo`).
/// The child prints one JSON handshake line `{"url": ..., "token": ...}` on stdout.
actor DerotService {
    struct Handshake: Decodable { let url: String; let token: String }

    private var base: URL?
    private var token = ""
    private var process: Process?
    private let stdinPipe = Pipe()

    func start() async throws {
        if base != nil { return }
        let env = ProcessInfo.processInfo.environment
        if let u = env["DEROT_SERVICE_URL"], let url = URL(string: u) {
            base = url
            token = env["DEROT_SERVICE_TOKEN"] ?? ""
            return
        }
        let p = Process()
        if let embedded = Bundle.main.resourceURL?
            .appendingPathComponent("derot-service/derot-service"),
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

    private func get(_ path: String, _ query: [String: String]) async throws -> Data {
        try await start()
        guard let base else { throw URLError(.badURL) }
        var c = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        c.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
        var req = URLRequest(url: c.url!)
        req.setValue(token, forHTTPHeaderField: "X-Derot-Token")
        let (data, resp) = try await URLSession.shared.data(for: req)
        if let http = resp as? HTTPURLResponse, http.statusCode != 200 {
            let msg = String(data: data, encoding: .utf8) ?? "HTTP \(http.statusCode)"
            throw NSError(domain: "derot", code: http.statusCode,
                          userInfo: [NSLocalizedDescriptionKey: msg])
        }
        return data
    }

    private static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    func session(_ folder: String) async throws -> SessionInfo {
        try Self.decoder.decode(SessionInfo.self, from: await get("api/session", ["folder": folder]))
    }

    func frame(_ path: String) async throws -> FrameDetail {
        try Self.decoder.decode(FrameDetail.self, from: await get("api/frame", ["path": path]))
    }

    func preview(_ path: String) async throws -> Data {
        try await get("api/preview", ["path": path])
    }
}
