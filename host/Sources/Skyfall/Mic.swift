import AVFoundation
import CoreAudio

/// Records one utterance as 16 kHz mono 16-bit PCM, from the default microphone, or from the Mac's
/// own microphone when the default one is a Bluetooth headset (see `preferredDevice`).
/// The microphone is open only between `start()` and `stop()`, and nothing is written to disk.
final class Mic: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    static let sampleRate: Double = 16_000
    static let maxSeconds: Double = 60

    private var session: AVCaptureSession?
    private let queue = DispatchQueue(label: "skyfall.mic")
    private let lock = NSLock()
    private var pcm = Data()
    private(set) var isRecording = false
    /// Called on the audio queue with each chunk of samples, while recording.
    var onChunk: ((Data) -> Void)?
    /// Called on the audio queue with the loudness (0 to 1) and length of each chunk, for the waveform.
    static var onLevel: ((_ rms: Double, _ seconds: Double) -> Void)?

    /// Ask for microphone access if it has not been decided yet.
    static func requestAccess(_ done: @escaping (Bool) -> Void) {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: done(true)
        case .notDetermined: AVCaptureDevice.requestAccess(for: .audio) { ok in DispatchQueue.main.async { done(ok) } }
        default: done(false)
        }
    }

    /// The microphone to record from.
    ///
    /// A Bluetooth headset that is asked for its microphone drops to its phone-call mode: the sound
    /// it sends is telephone quality, the first half second or so is lost while it switches, and
    /// whatever it is playing turns to mono. Speech to text gets words wrong on that, so the Mac's
    /// own microphone is used instead when there is one.
    static func preferredDevice() -> AVCaptureDevice? {
        guard let current = AVCaptureDevice.default(for: .audio) else { return nil }
        let bluetooth = [kAudioDeviceTransportTypeBluetooth, kAudioDeviceTransportTypeBluetoothLE]
        guard bluetooth.contains(UInt32(bitPattern: current.transportType)) else { return current }
        let all = AVCaptureDevice.DiscoverySession(deviceTypes: [.microphone], mediaType: .audio, position: .unspecified).devices
        return all.first { UInt32(bitPattern: $0.transportType) == kAudioDeviceTransportTypeBuiltIn } ?? current
    }

    func start() throws {
        guard !isRecording else { return }
        guard let device = Mic.preferredDevice() else {
            throw NSError(domain: "Skyfall", code: 20, userInfo: [NSLocalizedDescriptionKey: "No microphone is available."])
        }
        let session = AVCaptureSession()
        let input = try AVCaptureDeviceInput(device: device)
        let output = AVCaptureAudioDataOutput()
        // The output converts to what the speech model takes, whatever the microphone records in.
        output.audioSettings = [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: Mic.sampleRate,
            AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
            AVLinearPCMIsNonInterleaved: false,
        ]
        guard session.canAddInput(input), session.canAddOutput(output) else {
            throw NSError(domain: "Skyfall", code: 21, userInfo: [NSLocalizedDescriptionKey: "The microphone could not be opened."])
        }
        session.addInput(input)
        session.addOutput(output)
        output.setSampleBufferDelegate(self, queue: queue)
        lock.withLock { pcm.removeAll(keepingCapacity: true) }
        session.startRunning()
        guard session.isRunning else {
            throw NSError(domain: "Skyfall", code: 21, userInfo: [NSLocalizedDescriptionKey: "The microphone could not be opened."])
        }
        self.session = session
        isRecording = true
    }

    /// What has been recorded so far, for a live transcript while the key is held.
    var soFar: Data { lock.withLock { pcm } }

    /// Stop and return what was recorded.
    func stop() -> Data {
        guard isRecording else { return Data() }
        isRecording = false
        session?.stopRunning()
        session = nil
        queue.sync {}  // let the last chunk land
        return lock.withLock { pcm }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard let block = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }
        let length = CMBlockBufferGetDataLength(block)
        guard length > 0 else { return }
        var bytes = Data(count: length)
        let copied = bytes.withUnsafeMutableBytes { CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: length, destination: $0.baseAddress!) }
        guard copied == kCMBlockBufferNoErr else { return }
        if let onLevel = Mic.onLevel {
            let sum = bytes.withUnsafeBytes { $0.bindMemory(to: Int16.self).reduce(0.0) { $0 + pow(Double($1) / 32768, 2) } }
            onLevel((sum / Double(max(length / 2, 1))).squareRoot(), Double(length / 2) / Mic.sampleRate)
        }
        if let onChunk {
            onChunk(bytes)  // continuous listening keeps its own buffer
            return
        }
        lock.withLock {
            if pcm.count < Int(Mic.maxSeconds * Mic.sampleRate) * 2 { pcm.append(bytes) }
        }
    }
}

/// Hands-free listening: keeps the microphone open, finds where speech starts and ends by
/// loudness, and reports each utterance. No audio leaves the Mac and none is stored.
final class VoiceListener {
    var onSpeechStart: (() -> Void)?
    /// The utterance so far, about every 0.7 s, for a live transcript.
    var onPartial: ((Data) -> Void)?
    var onUtterance: ((Data) -> Void)?
    /// Something loud that was too short to be speech.
    var onFalseStart: (() -> Void)?

    private let mic = Mic()
    private let queue = DispatchQueue(label: "skyfall.voice")
    private static let frame = 320  // samples: 20 ms
    private var pending = Data()
    private var preroll: [Data] = []
    private var utterance = Data()
    private var noise: Float = 0.003
    private var speaking = false
    private var loudRun = 0, quietRun = 0, voicedFrames = 0, framesSincePartial = 0
    private(set) var isListening = false

    func start() throws {
        guard !isListening else { return }
        queue.sync { self.reset() }
        mic.onChunk = { [weak self] chunk in self?.queue.async { self?.feed(chunk) } }
        try mic.start()
        isListening = true
    }

    func stop() {
        guard isListening else { return }
        isListening = false
        _ = mic.stop()
        mic.onChunk = nil
        queue.sync { self.reset() }
    }

    private func reset() {
        pending.removeAll(); preroll.removeAll(); utterance.removeAll()
        speaking = false; loudRun = 0; quietRun = 0; voicedFrames = 0; framesSincePartial = 0
    }

    private func feed(_ chunk: Data) {
        pending.append(chunk)
        let bytes = Self.frame * 2
        while pending.count >= bytes {
            let frame = pending.prefix(bytes)
            pending.removeFirst(bytes)
            process(Data(frame))
        }
    }

    private func process(_ frame: Data) {
        let level: Float = frame.withUnsafeBytes { raw in
            let samples = raw.bindMemory(to: Int16.self)
            var sum: Float = 0
            for s in samples { let v = Float(s) / 32768; sum += v * v }
            return (sum / Float(max(samples.count, 1))).squareRoot()
        }
        // Speech has to stand clear of the room's background level.
        let loud = level > max(noise * 2.5, 0.012)
        if !speaking {
            if !loud { noise = min(0.05, noise * 0.95 + level * 0.05) }
            loudRun = loud ? loudRun + 1 : 0
            preroll.append(frame)
            if preroll.count > 25 { preroll.removeFirst() }  // 0.5 s before speech is detected
            if loudRun >= 6 {  // 120 ms of sound
                speaking = true
                utterance = preroll.reduce(into: Data()) { $0.append($1) }
                preroll.removeAll()
                voicedFrames = loudRun; quietRun = 0; framesSincePartial = 0
                let cb = onSpeechStart
                DispatchQueue.main.async { cb?() }
            }
            return
        }
        utterance.append(frame)
        if loud { voicedFrames += 1; quietRun = 0 } else { quietRun += 1 }
        framesSincePartial += 1
        if framesSincePartial >= 35, quietRun < 10 {
            framesSincePartial = 0
            let copy = utterance, cb = onPartial
            DispatchQueue.main.async { cb?(copy) }
        }
        let tooLong = utterance.count >= Int(30 * Mic.sampleRate) * 2
        if quietRun >= 40 || tooLong {  // 0.8 s of quiet ends the utterance
            let done = utterance, voiced = voicedFrames
            reset()
            let finish = onUtterance, cancel = onFalseStart
            DispatchQueue.main.async { if voiced >= 8 { finish?(done) } else { cancel?() } }  // "stop" is only about 0.2 s of sound
        }
    }
}
