import AVFoundation
import CoreAudio

/// Records one utterance as 16 kHz mono 16-bit PCM, from the default microphone, or from the Mac's
/// own microphone when the default one is a Bluetooth headset (see `InputDevice`).
/// The microphone is open only between `start()` and `stop()`, and nothing is written to disk.
final class Mic {
    static let sampleRate: Double = 16_000
    static let maxSeconds: Double = 60

    private var engine = AVAudioEngine()
    private let lock = NSLock()
    private var pcm = Data()
    private var converter: AVAudioConverter?
    private(set) var isRecording = false
    /// Called on the audio thread with each chunk of converted samples, while recording.
    var onChunk: ((Data) -> Void)?

    private let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Mic.sampleRate, channels: 1, interleaved: true)!

    /// Ask for microphone access if it has not been decided yet.
    static func requestAccess(_ done: @escaping (Bool) -> Void) {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: done(true)
        case .notDetermined: AVCaptureDevice.requestAccess(for: .audio) { ok in DispatchQueue.main.async { done(ok) } }
        default: done(false)
        }
    }

    func start() throws {
        guard !isRecording else { return }
        // A new engine each time: an old one keeps the format of the microphone it first saw, and
        // plays back at the wrong speed after the microphone changes (headphones joining or leaving).
        engine = AVAudioEngine()
        let input = engine.inputNode
        if var device = InputDevice.builtInInsteadOfBluetooth(), let unit = input.audioUnit {
            AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                 &device, UInt32(MemoryLayout<AudioDeviceID>.size))  // on failure the default stays
        }
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, let converter = AVAudioConverter(from: format, to: target) else {
            throw NSError(domain: "Skyfall", code: 20, userInfo: [NSLocalizedDescriptionKey: "No microphone is available."])
        }
        self.converter = converter
        lock.withLock { pcm.removeAll(keepingCapacity: true) }
        input.installTap(onBus: 0, bufferSize: 2048, format: format) { [weak self] buffer, _ in self?.append(buffer) }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            throw error
        }
        isRecording = true
    }

    /// Stop and return what was recorded.
    func stop() -> Data {
        guard isRecording else { return Data() }
        isRecording = false
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        return lock.withLock { pcm }
    }

    private func append(_ buffer: AVAudioPCMBuffer) {
        guard let converter else { return }
        let ratio = Mic.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 32
        guard let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else { return }
        var fed = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        guard error == nil, out.frameLength > 0, let samples = out.int16ChannelData else { return }
        let bytes = Data(bytes: samples[0], count: Int(out.frameLength) * 2)
        if let onChunk {
            onChunk(bytes)  // continuous listening keeps its own buffer
            return
        }
        lock.withLock {
            if pcm.count < Int(Mic.maxSeconds * Mic.sampleRate) * 2 { pcm.append(bytes) }
        }
    }
}

/// Which microphone to record from.
///
/// A Bluetooth headset that is asked for its microphone drops to its phone-call mode: the sound it
/// sends is telephone quality, the first half second or so is lost while it switches, and whatever
/// it is playing turns to mono. Speech to text gets words wrong on that, so the Mac's own
/// microphone is used when there is one.
enum InputDevice {
    /// The built-in microphone if the default input is Bluetooth, otherwise nil (keep the default).
    static func builtInInsteadOfBluetooth() -> AudioDeviceID? {
        guard let current: AudioDeviceID = value(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice),
              let kind = transport(current),
              kind == kAudioDeviceTransportTypeBluetooth || kind == kAudioDeviceTransportTypeBluetoothLE
        else { return nil }
        return devices().first { transport($0) == kAudioDeviceTransportTypeBuiltIn && hasInput($0) }
    }

    private static func transport(_ device: AudioDeviceID) -> UInt32? {
        value(device, kAudioDevicePropertyTransportType)
    }

    private static func hasInput(_ device: AudioDeviceID) -> Bool {
        var address = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioObjectPropertyScopeInput, mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        return AudioObjectGetPropertyDataSize(device, &address, 0, nil, &size) == noErr && size > 0
    }

    private static func devices() -> [AudioDeviceID] {
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        let system = AudioObjectID(kAudioObjectSystemObject)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr else { return [] }
        var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
        guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &ids) == noErr else { return [] }
        return ids
    }

    private static func value<T: FixedWidthInteger>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> T? {
        var address = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var result: T = 0
        var size = UInt32(MemoryLayout<T>.size)
        return AudioObjectGetPropertyData(object, &address, 0, nil, &size, &result) == noErr ? result : nil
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
