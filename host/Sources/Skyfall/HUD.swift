import AppKit
import SwiftUI

/// A panel that only takes keyboard focus while the user is typing a command.
/// During a task it must not be key, or Skyfall's own keystrokes would land in it.
final class HUDPanel: NSPanel {
    var allowsKey = true
    override var canBecomeKey: Bool { allowsKey }
    override var canBecomeMain: Bool { false }

    /// Skyfall has no menu bar, so the usual Edit shortcuts have nothing to trigger.
    /// Route them to the field here, which is also what lets dictation tools that
    /// insert text by pasting (cmd+V) type into the command field.
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        let mods = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let action: Selector?
        switch (mods, event.charactersIgnoringModifiers?.lowercased()) {
        case (.command, "v"): action = #selector(NSText.paste(_:))
        case (.command, "c"): action = #selector(NSText.copy(_:))
        case (.command, "x"): action = #selector(NSText.cut(_:))
        case (.command, "a"): action = #selector(NSText.selectAll(_:))
        case (.command, "z"): action = Selector(("undo:"))
        case ([.command, .shift], "z"): action = Selector(("redo:"))
        default: action = nil
        }
        if let action, NSApp.sendAction(action, to: nil, from: self) { return true }
        return super.performKeyEquivalent(with: event)
    }
}

/// The floating window: where it is, how big it is, and when it has the keyboard.
/// What it shows is in `PanelModel`, and how that looks is in `PanelView`.
final class HUD: NSObject, NSWindowDelegate {
    let model = PanelModel()

    private let panel: HUDPanel
    private let glass: NSView
    private let clip = NSView()
    private let content: NSHostingView<PanelView>
    private var closedByUser = false
    private var beforeListening: PanelModel.Phase?

    override init() {
        panel = HUDPanel(
            contentRect: NSRect(x: 0, y: 0, width: Style.width, height: 140),
            styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false
        )
        content = NSHostingView(rootView: PanelView(model: model))
        glass = HUD.makeGlass()
        super.init()
        panel.title = "Skyfall"
        panel.delegate = self
        panel.isReleasedWhenClosed = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.animationBehavior = .none  // it leaves and returns for an instant to hand the keyboard back

        // The words sit in a view that keeps its size while the glass around it changes shape.
        content.sizingOptions = []
        clip.wantsLayer = true
        clip.layer?.masksToBounds = true
        clip.addSubview(content)
        let paper = NSHostingView(rootView: Rectangle().fill(Style.paper))
        paper.sizingOptions = []
        clip.addSubview(paper, positioned: .below, relativeTo: content)
        if #available(macOS 26, *), let glass = glass as? NSGlassEffectView {
            glass.contentView = clip
            panel.contentView = glass
        } else {
            clip.frame = glass.bounds
            clip.autoresizingMask = [.width, .height]
            glass.addSubview(clip)
            panel.contentView = glass
        }
        paper.autoresizingMask = [.width, .height]
        paper.frame = clip.bounds

        restorePlace()
        size = NSSize(width: Style.width, height: 140)
        panel.setFrame(frame(for: size), display: false)
        arrange()

        model.onHeight = { [weak self] height in
            guard let self, !self.model.tucked else { return }
            self.cardHeight = height
            self.resize()
        }
        model.onTuck = { [weak self] in self?.tuck($0) }
        model.onHide = { [weak self] in self?.hide() }
        model.onFocus = { [weak self] in self?.focusChanged() }
        model.onEscape = { [weak self] in
            guard let self else { return }
            if self.model.phase == .done || self.model.phase == .stopped { self.model.onDismiss() } else { self.panel.makeFirstResponder(nil); self.releaseFocus() }
        }
        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            guard let self else { return }
            self.panel.setFrame(self.frame(for: self.size), display: true)
        }
    }

    private static func makeGlass() -> NSView {
        if #available(macOS 26, *) {
            let glass = NSGlassEffectView()
            glass.cornerRadius = Style.radius
            return glass
        }
        let glass = NSVisualEffectView()
        glass.material = .popover
        glass.state = .active
        glass.blendingMode = .behindWindow
        return glass
    }

    private func roundCorners() {
        let radius = size.width < 120 ? min(size.width, size.height) / 2 : min(Style.radius, size.height / 2)
        clip.layer?.cornerRadius = radius
        clip.layer?.cornerCurve = .continuous
        if #available(macOS 26, *), let glass = glass as? NSGlassEffectView {
            glass.cornerRadius = radius
        } else if let glass = glass as? NSVisualEffectView, glass.maskImage?.capInsets.top != radius {
            let edge = radius * 2 + 1
            let mask = NSImage(size: NSSize(width: edge, height: edge), flipped: false) { box in
                NSColor.black.setFill()
                NSBezierPath(roundedRect: box, xRadius: radius, yRadius: radius).fill()
                return true
            }
            mask.capInsets = NSEdgeInsets(top: radius, left: radius, bottom: radius, right: radius)
            mask.resizingMode = .stretch
            glass.maskImage = mask
        }
    }

    // MARK: size

    /// The corner that stays put when the panel grows or shrinks: the one nearest a corner of the screen.
    private struct Place { var corner: NSPoint; var right: Bool; var bottom: Bool }
    private var place = Place(corner: .zero, right: true, bottom: false)
    private var size = NSSize(width: Style.width, height: 140)
    private var goal = NSSize(width: Style.width, height: 140)
    private var speed = CGVector.zero
    private var cardHeight: CGFloat = 140
    private var link: CADisplayLink?
    private var lastFrame: CFTimeInterval = 0

    private func resize() {
        let new = model.tucked ? NSSize(width: Style.orb, height: Style.orb) : NSSize(width: Style.width, height: ceil(cardHeight))
        guard new != goal || link == nil && new != size else { return }
        goal = new
        if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion || !panel.isVisible {
            size = goal
            apply()
            return
        }
        guard link == nil else { return }
        speed = .zero
        lastFrame = 0
        link = content.displayLink(target: self, selector: #selector(step(_:)))
        link?.add(to: .main, forMode: .common)
    }

    /// One frame of a spring that takes the panel to its new size without overshooting much.
    @objc private func step(_ link: CADisplayLink) {
        let now = link.targetTimestamp
        let dt = lastFrame == 0 ? 1 / 60 : min(now - lastFrame, 1 / 30)
        lastFrame = now
        let stiffness = 420.0, damping = 37.0
        for _ in 0..<4 {  // small steps keep the spring steady
            let h = dt / 4
            speed.dx += (stiffness * (goal.width - size.width) - damping * speed.dx) * h
            speed.dy += (stiffness * (goal.height - size.height) - damping * speed.dy) * h
            size.width += speed.dx * h
            size.height += speed.dy * h
        }
        if abs(goal.width - size.width) < 0.4, abs(goal.height - size.height) < 0.4, abs(speed.dx) < 8, abs(speed.dy) < 8 {
            size = goal
            link.invalidate()
            self.link = nil
        }
        apply()
    }

    private func apply() {
        panel.setFrame(frame(for: size), display: true)
        arrange()
        panel.invalidateShadow()
    }

    private func arrange() {
        roundCorners()
        // Tall enough for any card, with its top at the panel's top. What does not fit is cut off by the glass.
        let tall: CGFloat = 900
        content.frame = NSRect(x: 0, y: panel.frame.height - tall, width: Style.width, height: tall)
    }

    private func frame(for exact: NSSize) -> NSRect {
        let size = NSSize(width: exact.width.rounded(), height: exact.height.rounded())  // whole points, so the still edge stays still
        var box = NSRect(
            x: place.right ? place.corner.x - size.width : place.corner.x,
            y: place.bottom ? place.corner.y : place.corner.y - size.height, width: size.width, height: size.height)
        // Never off the edge, however tall an answer is.
        if let area = (NSScreen.screens.first { $0.frame.contains(place.corner) } ?? NSScreen.main)?.visibleFrame {
            box.origin.x = min(max(box.minX, area.minX + 8), area.maxX - size.width - 8)
            box.origin.y = min(max(box.minY, area.minY + 8), area.maxY - size.height - 8)
        }
        return NSRect(x: box.minX.rounded(), y: box.minY.rounded(), width: box.width, height: box.height)
    }

    // MARK: place

    private func restorePlace() {
        let area = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        place = Place(corner: NSPoint(x: area.maxX - 16, y: area.maxY - 12), right: true, bottom: false)
        guard let saved = UserDefaults.standard.dictionary(forKey: "panelPlace"),
              let x = saved["x"] as? Double, let y = saved["y"] as? Double else { return }
        let corner = NSPoint(x: x, y: y)
        // A screen that has since been unplugged does not count.
        guard NSScreen.screens.contains(where: { $0.frame.insetBy(dx: -1, dy: -1).contains(corner) }) else { return }
        place = Place(corner: corner, right: saved["right"] as? Bool ?? true, bottom: saved["bottom"] as? Bool ?? false)
    }

    func windowDidMove(_ notification: Notification) {
        // Only when the user dragged it: the panel's own resizing moves it too.
        guard link == nil, NSEvent.pressedMouseButtons & 1 == 1, let screen = panel.screen else { return }
        let box = panel.frame, area = screen.visibleFrame
        place.right = box.midX > area.midX
        place.bottom = box.midY < area.midY - area.height * 0.12
        place.corner = NSPoint(x: place.right ? box.maxX : box.minX, y: place.bottom ? box.minY : box.maxY)
        UserDefaults.standard.set(
            ["x": place.corner.x, "y": place.corner.y, "right": place.right, "bottom": place.bottom] as [String: Any], forKey: "panelPlace")
    }

    // MARK: showing and the keyboard

    func show() { panel.orderFrontRegardless() }

    /// Bring the panel back, for an approval, a finished answer, or when asked for from the menu bar.
    func reveal() {
        closedByUser = false
        tuck(false)
        panel.orderFrontRegardless()
    }

    var isShown: Bool { panel.isVisible && !model.tucked }
    var hasKeyboard: Bool { panel.isKeyWindow }

    /// Skyfall keeps running in the menu bar.
    private func hide() {
        closedByUser = true
        panel.orderOut(nil)
    }

    private func tuck(_ away: Bool) {
        guard model.tucked != away else { return }
        if away, hasKeyboard { releaseFocus() }
        model.tucked = away
        resize()
        arrange()
    }

    /// Give the command field keyboard focus (from the menu bar item or the shortcut).
    func focusInput() {
        reveal()
        panel.allowsKey = true
        panel.makeKeyAndOrderFront(nil)
        model.wantsFocus = true
        // The field may only appear once the card has changed, so ask again when it is there.
        for delay in [0.0, 0.06, 0.2] {
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
                guard let self, self.model.wantsFocus, self.panel.isKeyWindow, let field = self.model.field, field.window === self.panel else { return }
                self.model.wantsFocus = false
                self.panel.makeFirstResponder(field)
            }
        }
    }

    /// Hand keyboard focus back to whichever app the user was in.
    func releaseFocus() {
        panel.allowsKey = false
        model.wantsFocus = false
        defer { if acceptsTyping { panel.allowsKey = true } }
        guard !closedByUser else { return }
        panel.orderOut(nil)
        panel.orderFrontRegardless()
    }

    private var acceptsTyping: Bool {
        switch model.phase {
        case .working, .approval, .guide, .listening, .transcribing: return false
        default: return true
        }
    }

    func windowDidBecomeKey(_ notification: Notification) { focusChanged() }
    func windowDidResignKey(_ notification: Notification) { focusChanged() }

    private func focusChanged() {
        let editing = (panel.firstResponder as? NSTextView)?.delegate === model.field && model.field != nil
        model.focused = panel.isKeyWindow && editing
    }

    /// Whether a point on the main screen (top-left origin) is under the panel.
    func covers(_ point: CGPoint) -> Bool {
        guard panel.isVisible, let screen = NSScreen.screens.first else { return false }
        return panel.frame.insetBy(dx: -3, dy: -3).contains(NSPoint(x: point.x, y: screen.frame.maxY - point.y))
    }

    /// Let a click go to what is under the panel, which fades so the user can see it happen.
    func stepAside(_ aside: Bool) {
        panel.ignoresMouseEvents = aside
        panel.animator().alphaValue = aside ? 0.25 : 1
    }

    // MARK: what it shows

    private func enter(_ phase: PanelModel.Phase) {
        beforeListening = nil
        let changed = model.phase != phase
        model.phase = phase
        switch phase {
        case .starting: model.motion.set(.starting)
        case .listening: model.motion.set(.listening)
        case .transcribing: model.motion.set(.thinking)
        case .working: model.motion.set(model.acting ? .acting : .thinking)
        case .approval, .guide: model.motion.set(.waiting)
        default: model.motion.set(.still)
        }
        if phase == .done, changed { model.motion.flourish() }
        panel.allowsKey = acceptsTyping
        if changed, let words = phase.announcement { announce(words) }
    }

    /// Tell VoiceOver, since the panel changes without having the keyboard.
    private func announce(_ words: String) {
        let more = model.phase == .approval || model.phase == .guide ? ". \(model.question)" : ""
        NSAccessibility.post(element: panel, notification: .announcementRequested, userInfo: [
            .announcement: words + more, .priority: NSAccessibilityPriorityLevel.high.rawValue,
        ])
    }

    func showSetup(_ permissions: [PanelModel.Permission]) {
        if model.permissions != permissions { model.permissions = permissions }
        if model.phase != .setup { enter(.setup) }
    }

    func showStarting(_ title: String, _ detail: String = "") {
        model.title = title
        model.detail = detail
        if model.phase != .starting { enter(.starting) }
    }

    /// Ready for a task. `notice`: one line under the field, about something that just changed.
    func showReady(_ notice: String = "") {
        enter(.ready)
        note(notice)
    }

    /// Say something in passing, without replacing an answer the user may still be reading.
    func note(_ text: String) {
        model.notice = text
        guard !text.isEmpty else { return }
        // Long enough to read: about fifteen letters a second, and a moment to notice it.
        DispatchQueue.main.asyncAfter(deadline: .now() + 4 + Double(text.count) / 15) { [weak self] in
            if self?.model.notice == text { self?.model.notice = "" }
        }
    }

    func showFailure(_ title: String, _ detail: String, canRetry: Bool) {
        model.title = title
        model.detail = detail
        model.canRetry = canRetry
        enter(.failed)
        reveal()
    }

    func beginTask(_ text: String) {
        model.task = text
        model.steps = []
        model.answer = ""; model.detail = ""; model.notice = ""; model.summary = ""; model.queued = ""
        model.acting = false
        model.stopping = false
        model.showSteps = false
        model.startedAt = Date()
        model.remember(text)
        enter(.working)
    }

    func addStep(_ text: String, kind: String) {
        // The engine quotes what it types the way Python does.
        let shown = text.replacing(#/\btype (['"])(.*)\1/#.ignoresCase()) { "type “\($0.2)”" }
        model.steps.append(PanelModel.Step(id: model.steps.count, text: shown.prefix(1).uppercased() + shown.dropFirst(), kind: kind))
        let again = model.acting
        model.acting = true
        if model.phase == .working { model.motion.set(.acting); if again { model.motion.nudge() } }
    }

    func showThinking() {
        model.acting = false
        if model.phase == .working { model.motion.set(.thinking) }
    }

    func showWorking() { enter(.working) }
    func showPaused() { enter(.paused) }

    func showStopping() {
        model.stopping = true
        enter(.working)
    }

    func ask(_ question: String, reason: String, guide: Bool) {
        model.question = question
        model.reason = reason
        enter(guide ? .guide : .approval)
        reveal()
    }

    /// The user is speaking. What was showing comes back if it turns out to be nothing.
    func beginListening() {
        let before = beforeListening ?? (model.phase == .listening || model.phase == .transcribing ? nil : model.phase)
        model.transcript = ""
        model.meter.clear()
        enter(.listening)
        beforeListening = before
    }

    func hearing(_ words: String) { if model.phase == .listening { model.transcript = words } }

    func beginTranscribing() {
        let before = beforeListening
        enter(.transcribing)
        beforeListening = before
    }

    /// Nothing was said, or it was not for Skyfall: back to what was showing.
    func endListening() {
        guard model.phase == .listening || model.phase == .transcribing else { return }
        enter(beforeListening ?? .ready)
    }

    func finish(title: String, answer: String, detail: String = "", summary: String, speed: String = "", stopped: Bool = false) {
        model.title = title
        model.answer = answer
        model.detail = detail
        model.summary = summary
        model.speed = speed
        model.acting = false
        model.stopping = false
        model.showSteps = false
        enter(stopped ? .stopped : .done)
    }
}
