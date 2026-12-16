import SwiftUI

/// Skyfall's mark: squares inside squares, each turned by the same angle and just touching the one around it.
///
/// Everything about it follows from that one angle, the twist. At 20° it is the logo. Moving the
/// twist winds the squares in and out, and it stays the logo all the way, so the mark itself can
/// show what Skyfall is doing: it follows the user's voice, winds while the model is thinking,
/// makes a quarter turn for each action, and comes to rest when there is nothing to do.
enum MarkShape {
    static let restingTwist = 20.0
    private static let squares = 5

    static func draw(in context: GraphicsContext, size: CGSize, twist: Double, turn: Double = 0, scale: Double = 1, colour: GraphicsContext.Shading) {
        var context = context
        let side = min(size.width, size.height)
        context.translateBy(x: size.width / 2, y: size.height / 2)
        context.rotate(by: .degrees(turn))
        let angle = twist * .pi / 180
        let shrink = 1 / (cos(angle) + sin(angle))  // the next square's corners rest on this one's sides
        var edge = side * 0.8 * scale
        let line = StrokeStyle(lineWidth: side * 0.0417, lineJoin: .miter)
        for n in 0..<squares {
            let path = Path(CGRect(x: -edge / 2, y: -edge / 2, width: edge, height: edge))
                .applying(CGAffineTransform(rotationAngle: angle * Double(n)))
            if n == squares - 1 { context.fill(path, with: colour) }
            context.stroke(path, with: colour, style: line)
            edge *= shrink
        }
    }
}

/// How the mark is moving. Each frame eases towards where it should be, so states blend into one another.
final class MarkMotion: ObservableObject {
    enum Activity { case still, starting, listening, thinking, acting, waiting }

    /// Nothing is moving, so nothing needs to be drawn.
    @Published private(set) var resting = true
    private(set) var twist = MarkShape.restingTwist, turn = 0.0, scale = 1.0
    private var activity = Activity.still
    private var last = 0.0, since = 0.0, turnGoal = 0.0

    func set(_ new: Activity) {
        guard new != activity else { return }
        if new == .acting { turnGoal += 90 }
        activity = new
        since = 0
        if new != .still || twist != MarkShape.restingTwist { resting = false }
    }

    /// One more action of the same kind: turn again.
    func nudge() { if activity == .acting { turnGoal += 90; resting = false } }

    /// Finished: the squares wind up tight, then settle into the logo.
    func flourish() { twist = 58; resting = false }

    func advance(to now: Double, level: Double) {
        let dt = min(max(now - last, 0), 0.1)
        last = now
        since += dt
        var goal = MarkShape.restingTwist, size = 1.0, speed = 9.0
        switch activity {
        case .still: speed = 6
        case .starting: goal = 29 + 23 * sin(since * 1.5 - .pi / 2)
        case .thinking: goal = 27 + 17 * sin(since * 2.4 - 0.4)
        case .listening:
            goal = 14 + 40 * level
            size = 0.94 + 0.14 * level
            speed = 18
        case .acting: goal = 24
        case .waiting: size = 1 + 0.06 * sin(since * 3)
        }
        func ease(_ value: Double, _ target: Double, _ k: Double) -> Double { value + (target - value) * (1 - exp(-dt * k)) }
        twist = ease(twist, goal, speed)
        scale = ease(scale, size, 12)
        turn = ease(turn, turnGoal, 11)
        if activity == .still, !resting, abs(twist - goal) < 0.05, abs(turn - turnGoal) < 0.1, abs(scale - 1) < 0.002 {
            twist = goal; scale = 1; turn = 0; turnGoal = 0  // a quarter turn looks the same as none
            DispatchQueue.main.async { if self.activity == .still { self.resting = true } }
        }
    }
}

/// The mark, alive.
struct MarkView: View {
    @ObservedObject var motion: MarkMotion
    let meter: VoiceMeter
    let colour: Color
    let size: CGFloat
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        // 30 frames a second is smooth at this size and leaves the graphics processor to the model.
        TimelineView(.animation(minimumInterval: 1 / 30, paused: motion.resting || reduceMotion)) { time in
            Canvas { context, size in
                if !reduceMotion { motion.advance(to: time.date.timeIntervalSinceReferenceDate, level: meter.smooth) }
                MarkShape.draw(
                    in: context, size: size, twist: reduceMotion ? MarkShape.restingTwist : motion.twist,
                    turn: reduceMotion ? 0 : motion.turn, scale: reduceMotion ? 1 : motion.scale, colour: .color(colour))
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)  // the words beside it say the same
    }
}

/// How loud the microphone is, for the mark and the waveform. Used only for drawing; no sound is kept.
final class VoiceMeter {
    static let bars = 46
    private(set) var history = [Double](repeating: 0, count: VoiceMeter.bars)
    private(set) var smooth = 0.0
    private var peak = 0.0, samples = 0

    /// `rms`: the loudness of one chunk of sound, 0 to 1. Call on the main thread.
    func hear(rms: Double, seconds: Double) {
        // Speech sits around 0.01 to 0.2, and loudness is heard in ratios, so use decibels.
        let level = min(max((20 * log10(max(rms, 0.00001)) + 50) / 38, 0), 1)
        smooth += (level - smooth) * (level > smooth ? 0.5 : 0.2)
        peak = max(peak, level)
        samples += Int(seconds * 1000)
        if samples >= 50 {  // one bar for each twentieth of a second
            history.removeFirst()
            history.append(peak)
            peak = 0
            samples = 0
        }
    }

    func clear() {
        history = [Double](repeating: 0, count: Self.bars)
        smooth = 0; peak = 0; samples = 0
    }
}

/// The last few seconds of sound, newest on the right.
struct Waveform: View {
    let meter: VoiceMeter
    let colour: Color

    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30)) { time in
            Canvas { context, size in
                _ = time.date
                let step = size.width / Double(VoiceMeter.bars)
                for (n, level) in meter.history.enumerated() {
                    let height = max(3, level * size.height)
                    let bar = CGRect(x: Double(n) * step, y: (size.height - height) / 2, width: 3, height: height)
                    // Older sound fades towards the left edge.
                    context.opacity = level > 0.02 ? 0.35 + 0.65 * Double(n) / Double(VoiceMeter.bars) : 0.28
                    context.fill(Path(roundedRect: bar, cornerRadius: 1.5), with: .color(colour))
                }
            }
        }
        .accessibilityHidden(true)
    }
}
