import AppKit
import QuartzCore

/// A see-through, click-through layer over the screen that shows where Skyfall is acting:
/// a ring at the spot and a short label. It is hidden from Skyfall's own screenshots.
final class Overlay {
    private let window: NSWindow
    private let ring = CAShapeLayer()
    private let label = CATextLayer()
    private let box = CAShapeLayer()
    private let arrow = CAShapeLayer()
    private var generation = 0
    /// Notes written on the screen. Unlike the mark, they stay until `clearNotes()`.
    private var notes: [CALayer] = []
    private static let noteFont = NSFont.systemFont(ofSize: 13, weight: .regular)
    private static let radius: CGFloat = 20

    init() {
        let frame = NSScreen.main?.frame ?? .zero
        window = NSWindow(contentRect: frame, styleMask: .borderless, backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.ignoresMouseEvents = true
        window.level = .statusBar
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        window.isReleasedWhenClosed = false

        let view = NSView(frame: NSRect(origin: .zero, size: frame.size))
        view.wantsLayer = true
        window.contentView = view

        let d = Self.radius * 2
        ring.path = CGPath(ellipseIn: CGRect(x: 0, y: 0, width: d, height: d), transform: nil)
        ring.bounds = CGRect(x: 0, y: 0, width: d, height: d)
        ring.lineWidth = 3
        ring.strokeColor = NSColor.controlAccentColor.cgColor
        ring.fillColor = NSColor.controlAccentColor.withAlphaComponent(0.18).cgColor
        ring.opacity = 0

        label.fontSize = 12
        label.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        label.foregroundColor = NSColor.white.cgColor
        label.backgroundColor = NSColor.black.withAlphaComponent(0.78).cgColor
        label.cornerRadius = 6
        label.alignmentMode = .center
        label.contentsScale = NSScreen.main?.backingScaleFactor ?? 2
        label.truncationMode = .end
        label.opacity = 0

        for shape in [box, arrow] {
            shape.fillColor = nil
            shape.strokeColor = NSColor.controlAccentColor.cgColor
            shape.lineWidth = 3
            shape.lineCap = .round
            shape.lineJoin = .round
            shape.opacity = 0
            view.layer?.addSublayer(shape)
        }
        box.fillColor = NSColor.controlAccentColor.withAlphaComponent(0.12).cgColor
        view.layer?.addSublayer(ring)
        view.layer?.addSublayer(label)
    }

    /// Show the ring at a screen point (global coordinates, top-left origin).
    /// With `hold`, it stays until `clear()`; otherwise it fades after a moment.
    ///
    /// - `outline`: the real bounds of the control, drawn as a rounded box instead of the ring.
    /// - `arrowFrom`: draw an arrow from there to the spot, for "go here" guidance.
    /// - `seconds`: how long it stays when not held.
    func show(at p: CGPoint, text: String, hold: Bool, outline: CGRect? = nil, arrowFrom: CGPoint? = nil, seconds: Double = 1.1) {
        guard let screen = NSScreen.main else { return }
        generation += 1
        let mine = generation
        window.setFrame(screen.frame, display: false)
        // Layers use a bottom-left origin; the point uses top-left.
        let centre = CGPoint(x: p.x, y: screen.frame.height - p.y)

        CATransaction.begin()
        CATransaction.setDisableActions(true)
        ring.position = centre
        ring.opacity = outline == nil ? 1 : 0
        var clearance = Self.radius
        if let outline {
            let rect = CGRect(x: outline.minX - 4, y: screen.frame.height - outline.maxY - 4, width: outline.width + 8, height: outline.height + 8)
            box.path = CGPath(roundedRect: rect, cornerWidth: 7, cornerHeight: 7, transform: nil)
            box.opacity = 1
            clearance = max(centre.y - rect.minY, rect.maxY - centre.y)
        } else {
            box.opacity = 0
        }
        if let from = arrowFrom.map({ CGPoint(x: $0.x, y: screen.frame.height - $0.y) }), hypot(from.x - centre.x, from.y - centre.y) > 90 {
            // Stop short of the target so the head does not cover it.
            let angle = atan2(centre.y - from.y, centre.x - from.x)
            let tip = CGPoint(x: centre.x - cos(angle) * (clearance + 8), y: centre.y - sin(angle) * (clearance + 8))
            let path = CGMutablePath()
            path.move(to: from)
            path.addLine(to: tip)
            for side in [-1.0, 1.0] {
                path.move(to: tip)
                path.addLine(to: CGPoint(x: tip.x - cos(angle + side * 0.45) * 14, y: tip.y - sin(angle + side * 0.45) * 14))
            }
            arrow.path = path
            arrow.opacity = 0.9
        } else {
            arrow.opacity = 0
        }
        let shown = String(text.prefix(60))
        label.string = shown
        let width = min(360, (shown as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: 12, weight: .medium)]).width + 16)
        label.bounds = CGRect(x: 0, y: 0, width: width, height: 20)
        // Below the ring, unless that would leave the screen.
        var y = centre.y - clearance - 18
        if y < 14 { y = centre.y + clearance + 18 }
        let x = min(max(centre.x, width / 2 + 6), screen.frame.width - width / 2 - 6)
        label.position = CGPoint(x: x, y: y)
        label.opacity = shown.isEmpty ? 0 : 1
        CATransaction.commit()

        let pulse = CABasicAnimation(keyPath: "transform.scale")
        pulse.fromValue = 1.9
        pulse.toValue = 1.0
        pulse.duration = 0.22
        pulse.timingFunction = CAMediaTimingFunction(name: .easeOut)
        ring.add(pulse, forKey: "pulse")
        window.orderFrontRegardless()

        if !hold {
            DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in
                guard let self, self.generation == mine else { return }
                self.clear()
            }
        }
    }

    func clear() {
        generation += 1
        ring.opacity = 0
        label.opacity = 0
        box.opacity = 0
        arrow.opacity = 0
        if notes.isEmpty { window.orderOut(nil) }
    }

    /// Write a note on the screen with a line to the thing it is about.
    ///
    /// - `anchor`: the thing (global coordinates, top-left origin).
    /// - `origin`, `width`: the note's top-left corner and width, chosen by the engine to sit in clear space.
    func addNote(number: Int, text: String, anchor: CGPoint, origin: CGPoint, width: CGFloat) {
        guard let screen = NSScreen.main, let root = window.contentView?.layer else { return }
        window.setFrame(screen.frame, display: false)
        let scale = screen.backingScaleFactor
        let pad: CGFloat = 9
        let width = min(max(width, 180), 340)
        let body = "\(number). \(text)" as NSString
        let measured = body.boundingRect(
            with: CGSize(width: width - 2 * pad, height: 400), options: [.usesLineFragmentOrigin, .usesFontLeading],
            attributes: [.font: Self.noteFont]
        )
        let height = ceil(measured.height) + 2 * pad
        // Keep the whole note on screen even if the real text is taller than the engine guessed.
        let left = min(max(origin.x, 6), screen.frame.width - width - 6)
        let top = min(max(origin.y, 6), screen.frame.height - height - 6)
        // Layers use a bottom-left origin.
        let rect = CGRect(x: left, y: screen.frame.height - top - height, width: width, height: height)
        let spot = CGPoint(x: anchor.x, y: screen.frame.height - anchor.y)

        let group = CALayer()
        group.frame = root.bounds

        // A line from the nearest edge of the note to the thing, ending in a dot on it.
        let near = CGPoint(x: min(max(spot.x, rect.minX), rect.maxX), y: min(max(spot.y, rect.minY), rect.maxY))
        let line = CAShapeLayer()
        let path = CGMutablePath()
        path.move(to: near)
        path.addLine(to: spot)
        path.addEllipse(in: CGRect(x: spot.x - 4, y: spot.y - 4, width: 8, height: 8))
        line.path = path
        line.strokeColor = NSColor.systemYellow.cgColor
        line.fillColor = NSColor.systemYellow.cgColor
        line.lineWidth = 2
        line.shadowOpacity = 0.5
        line.shadowRadius = 1.5
        line.shadowOffset = .zero
        group.addSublayer(line)

        let card = CALayer()
        card.frame = rect
        card.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.95, blue: 0.62, alpha: 0.97).cgColor
        card.cornerRadius = 8
        card.borderWidth = 1
        card.borderColor = NSColor.black.withAlphaComponent(0.18).cgColor
        card.shadowOpacity = 0.3
        card.shadowRadius = 6
        card.shadowOffset = CGSize(width: 0, height: -2)
        group.addSublayer(card)

        let words = CATextLayer()
        words.frame = rect.insetBy(dx: pad, dy: pad)
        words.string = NSAttributedString(string: body as String, attributes: [.font: Self.noteFont, .foregroundColor: NSColor.black])
        words.isWrapped = true
        words.contentsScale = scale
        group.addSublayer(words)

        root.addSublayer(group)
        notes.append(group)
        let fade = CABasicAnimation(keyPath: "opacity")
        fade.fromValue = 0
        fade.toValue = 1
        fade.duration = 0.18
        group.add(fade, forKey: "appear")
        window.orderFrontRegardless()
    }

    var hasNotes: Bool { !notes.isEmpty }

    func clearNotes() {
        notes.forEach { $0.removeFromSuperlayer() }
        notes = []
        if ring.opacity == 0, box.opacity == 0 { window.orderOut(nil) }
    }
}
