import AppKit
import QuartzCore

/// A soft light round the edge of the screen while Skyfall has the pointer and keyboard, so it is
/// never in doubt who is driving. It turns amber when Skyfall is waiting for the user.
///
/// It does not move by itself: a still layer costs the graphics processor nothing, and the model needs it.
final class Glow {
    enum State { case off, working, waiting }

    private let window: NSWindow
    private let sky = CAGradientLayer()
    private let edges = CALayer()
    private(set) var state = State.off
    private static let depth: CGFloat = 34

    init() {
        window = NSWindow(contentRect: NSScreen.main?.frame ?? .zero, styleMask: .borderless, backing: .buffered, defer: true)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.ignoresMouseEvents = true
        window.level = .statusBar
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        window.isReleasedWhenClosed = false
        let view = NSView()
        view.wantsLayer = true
        window.contentView = view
        sky.startPoint = CGPoint(x: 0, y: 1)
        sky.endPoint = CGPoint(x: 1, y: 0)
        sky.opacity = 0
        sky.mask = edges
        for (from, to) in [((0.5, 1.0), (0.5, 0.0)), ((0.5, 0.0), (0.5, 1.0)), ((0.0, 0.5), (1.0, 0.5)), ((1.0, 0.5), (0.0, 0.5))] {
            let edge = CAGradientLayer()
            // Falls off quickly, then slowly, as light does.
            edge.colors = [0.95, 0.42, 0.13, 0.0].map { NSColor.black.withAlphaComponent($0).cgColor }
            edge.locations = [0, 0.18, 0.5, 1]
            edge.startPoint = CGPoint(x: from.0, y: from.1)
            edge.endPoint = CGPoint(x: to.0, y: to.1)
            edges.addSublayer(edge)
        }
        view.layer?.addSublayer(sky)
    }

    func set(_ new: State) {
        guard new != state, let screen = NSScreen.main else { return }
        state = new
        if new != .off {
            window.setFrame(screen.frame, display: false)
            let box = CGRect(origin: .zero, size: screen.frame.size), d = Self.depth
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            sky.frame = box
            edges.frame = box
            let places = [
                CGRect(x: 0, y: box.height - d, width: box.width, height: d), CGRect(x: 0, y: 0, width: box.width, height: d),
                CGRect(x: 0, y: 0, width: d, height: box.height), CGRect(x: box.width - d, y: 0, width: d, height: box.height),
            ]
            for (edge, place) in zip(edges.sublayers ?? [], places) { edge.frame = place }
            CATransaction.commit()
            window.orderFrontRegardless()
        }
        CATransaction.begin()
        CATransaction.setAnimationDuration(0.6)
        if new != .off { sky.colors = (new == .waiting ? Self.dusk : Self.day).map(\.cgColor) }
        sky.opacity = new == .off ? 0 : new == .waiting ? 0.95 : 0.7
        CATransaction.commit()
        if new == .off {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { [weak self] in if self?.state == .off { self?.window.orderOut(nil) } }
        }
    }

    /// A moment brighter, as each action happens.
    func pulse() {
        guard state == .working else { return }
        let beat = CABasicAnimation(keyPath: "opacity")
        beat.fromValue = 1
        beat.toValue = 0.7
        beat.duration = 0.7
        beat.timingFunction = CAMediaTimingFunction(name: .easeOut)
        sky.add(beat, forKey: "pulse")
    }

    private static let day = [
        NSColor(srgbRed: 0.25, green: 0.60, blue: 1.00, alpha: 1), NSColor(srgbRed: 0.55, green: 0.80, blue: 1.00, alpha: 1),
        NSColor(srgbRed: 0.10, green: 0.42, blue: 0.95, alpha: 1), NSColor(srgbRed: 0.45, green: 0.74, blue: 1.00, alpha: 1),
    ]
    private static let dusk = [
        NSColor(srgbRed: 1.00, green: 0.66, blue: 0.22, alpha: 1), NSColor(srgbRed: 1.00, green: 0.80, blue: 0.45, alpha: 1),
        NSColor(srgbRed: 0.98, green: 0.50, blue: 0.16, alpha: 1), NSColor(srgbRed: 1.00, green: 0.74, blue: 0.36, alpha: 1),
    ]
}
