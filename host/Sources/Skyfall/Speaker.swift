import AVFoundation

/// Reads answers aloud with the Mac's built-in voice. Nothing is sent anywhere.
final class Speaker {
    private let synth = AVSpeechSynthesizer()
    static let maxCharacters = 700

    var isSpeaking: Bool { synth.isSpeaking }

    func speak(_ text: String) {
        stop()
        // Read the words, not the markup.
        var plain = text.replacingOccurrences(of: #"[*_`#>]+"#, with: "", options: .regularExpression)
        plain = plain.replacingOccurrences(of: #"\s*\n\s*"#, with: ". ", options: .regularExpression)
        plain = plain.replacingOccurrences(of: #"\.\s*\."#, with: ".", options: .regularExpression)
        plain = plain.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !plain.isEmpty else { return }
        if plain.count > Self.maxCharacters { plain = String(plain.prefix(Self.maxCharacters)) + ". The rest is on screen." }
        let utterance = AVSpeechUtterance(string: plain)
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate
        synth.speak(utterance)
    }

    func stop() {
        if synth.isSpeaking { synth.stopSpeaking(at: .immediate) }
    }
}
