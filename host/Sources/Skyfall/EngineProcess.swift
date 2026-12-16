import Foundation

/// Starts the Python engine as a child process and stops it when the app quits.
///
/// For development, set SKYFALL_ENGINE_URL and SKYFALL_TOKEN to connect to an
/// engine that is already running instead.
final class EngineProcess {
    struct Endpoint {
        let url: URL
        let token: String
    }

    enum LaunchError: LocalizedError {
        case noEngineDir
        case noUV
        var errorDescription: String? {
            switch self {
            case .noEngineDir: return "Could not find the engine folder. Set SKYFALL_ENGINE_DIR to the repo's engine directory."
            case .noUV: return "Could not find uv. Install it with: brew install uv"
            }
        }
    }

    private var process: Process?
    static let logURL = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Logs/Skyfall/engine.log")

    /// `model`: an MLX model id chosen in the app. Without one, SKYFALL_MODEL or the engine's default is used.
    /// `elements`: have the model press controls by their number in a list (see `AX.controls`).
    func start(model: String? = nil, elements: Bool = false) throws -> Endpoint {
        let env = ProcessInfo.processInfo.environment
        if let raw = env["SKYFALL_ENGINE_URL"], let url = URL(string: raw), let token = env["SKYFALL_TOKEN"] {
            return Endpoint(url: url, token: token)
        }
        guard let engineDir = Self.findEngineDir() else { throw LaunchError.noEngineDir }
        guard let uv = Self.findUV() else { throw LaunchError.noUV }

        let port = Self.freePort()
        let token = Self.randomToken()
        try FileManager.default.createDirectory(at: Self.logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: Self.logURL.path, contents: nil)
        let log = try FileHandle(forWritingTo: Self.logURL)

        let p = Process()
        p.executableURL = URL(fileURLWithPath: uv)
        var args = ["run", "--project", engineDir, "python", "-m", "skyfall_engine.server", "--port", String(port)]
        if let model = model ?? env["SKYFALL_MODEL"] { args += ["--model", model] }
        if env["SKYFALL_THINKING"] == "1" { args.append("--thinking") }
        if elements || env["SKYFALL_ELEMENTS"] == "1" { args.append("--elements") }
        p.arguments = args
        p.currentDirectoryURL = URL(fileURLWithPath: engineDir)
        var childEnv = env
        childEnv["SKYFALL_TOKEN"] = token  // passed by environment, never on the command line
        childEnv["PYTHONUNBUFFERED"] = "1"
        p.environment = childEnv
        p.standardOutput = log
        p.standardError = log
        try p.run()
        process = p
        return Endpoint(url: URL(string: "ws://127.0.0.1:\(port)")!, token: token)
    }

    func stop() {
        guard let p = process, p.isRunning else { return }
        p.terminate()
        process = nil
    }

    /// Stop the engine and wait for it to exit, so its memory is free before another model loads.
    func stopAndWait(seconds: Double = 8) {
        guard let p = process, p.isRunning else { return }
        process = nil
        p.terminate()
        let deadline = Date().addingTimeInterval(seconds)
        while p.isRunning, Date() < deadline { usleep(100_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }

    private static func findEngineDir() -> String? {
        let fm = FileManager.default
        var candidates: [String] = []
        if let dir = ProcessInfo.processInfo.environment["SKYFALL_ENGINE_DIR"] { candidates.append(dir) }
        // Inside an app bundle: Resources/engine-path holds the repo's engine directory.
        if let res = Bundle.main.resourceURL,
           let path = try? String(contentsOf: res.appendingPathComponent("engine-path"), encoding: .utf8) {
            candidates.append(path.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        // Run from the repo: walk up from the executable looking for engine/pyproject.toml.
        var dir = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent()
        for _ in 0..<6 {
            candidates.append(dir.appendingPathComponent("engine").path)
            dir.deleteLastPathComponent()
        }
        return candidates.first { fm.fileExists(atPath: $0 + "/pyproject.toml") }
    }

    private static func findUV() -> String? {
        let home = NSHomeDirectory()
        return ["/opt/homebrew/bin/uv", "/usr/local/bin/uv", "\(home)/.local/bin/uv", "\(home)/.cargo/bin/uv"]
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    /// Ask the OS for an unused local port.
    private static func freePort() -> Int {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        addr.sin_port = 0
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let bound = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { p -> Bool in
                bind(fd, p, len) == 0 && getsockname(fd, p, &len) == 0
            }
        }
        return bound ? Int(UInt16(bigEndian: addr.sin_port)) : 8765
    }

    private static func randomToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 24)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        return bytes.map { String(format: "%02x", $0) }.joined()
    }
}
