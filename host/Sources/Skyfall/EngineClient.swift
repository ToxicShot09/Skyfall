import Foundation

/// WebSocket connection to the engine. Messages are JSON text; a screen frame is a
/// `frame` message followed by one binary message with the JPEG bytes.
final class EngineClient: NSObject, URLSessionWebSocketDelegate {
    var onMessage: (([String: Any]) -> Void)?
    var onDisconnect: ((String) -> Void)?

    private let url: URL
    private let token: String
    private var session: URLSession!
    private var task: URLSessionWebSocketTask?
    private var closed = false

    init(url: URL, token: String) {
        self.url = url
        self.token = token
        super.init()
        session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
    }

    /// Connect, retrying while the engine process is still starting up.
    func connect(attempts: Int = 120) {
        closed = false
        let task = session.webSocketTask(with: url)
        task.maximumMessageSize = 8 * 1024 * 1024
        self.task = task
        task.resume()
        send(["type": "hello", "token": token]) { [weak self] error in
            guard let self else { return }
            if error != nil, attempts > 1, !self.closed {
                DispatchQueue.global().asyncAfter(deadline: .now() + 0.5) { self.connect(attempts: attempts - 1) }
            } else if let error {
                self.onDisconnect?("Could not reach the engine: \(error.localizedDescription)")
            } else {
                self.receive(task)
            }
        }
    }

    func close() {
        closed = true
        task?.cancel(with: .goingAway, reason: nil)
    }

    func send(_ message: [String: Any], completion: ((Error?) -> Void)? = nil) {
        guard let data = try? JSONSerialization.data(withJSONObject: message),
              let text = String(data: data, encoding: .utf8) else { return }
        task?.send(.string(text)) { completion?($0) }
    }

    /// Send a frame: the header first, then the JPEG. Sends on one task are delivered in order.
    /// `elements`: the controls on screen, when the engine asked for them (see `AX.controls`).
    func sendFrame(id: Int, jpeg: Data, frontmostApp: String?, elements: [[String: Any]] = []) {
        var header: [String: Any] = ["type": "frame", "id": id]
        if let frontmostApp { header["frontmost_app"] = frontmostApp }
        if !elements.isEmpty { header["elements"] = elements }
        send(header)
        task?.send(.data(jpeg)) { _ in }
    }

    /// Send one recorded utterance: the header first, then the PCM bytes.
    func sendAudio(_ pcm: Data, partial: Bool = false) {
        send(partial ? ["type": "audio", "partial": true] : ["type": "audio"])
        task?.send(.data(pcm)) { _ in }
    }

    private func receive(_ task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            guard let self, task === self.task else { return }
            switch result {
            case .failure(let error):
                if !self.closed { self.onDisconnect?("Lost the engine: \(error.localizedDescription)") }
            case .success(let message):
                if case .string(let text) = message,
                   let object = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any] {
                    self.onMessage?(object)
                }
                self.receive(task)
            }
        }
    }
}
