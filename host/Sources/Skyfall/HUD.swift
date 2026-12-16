import AppKit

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

/// A text field that wraps long text onto more lines and grows to fit, instead of scrolling sideways.
final class WrappingField: NSTextField {
    static let maxLines = 6
    var onHeightChange: (() -> Void)?
    private var lastHeight: CGFloat = 0

    override var intrinsicContentSize: NSSize {
        guard bounds.width > 0 else { return super.intrinsicContentSize }
        // While editing, the text lives in the field editor, so measure the current string ourselves.
        let text = currentEditor()?.string ?? stringValue
        let probe = text.isEmpty ? " " : text
        let font = self.font ?? .systemFont(ofSize: 14)
        let rect = (probe as NSString).boundingRect(
            with: NSSize(width: bounds.width - 8, height: .greatestFiniteMagnitude),
            options: [.usesLineFragmentOrigin, .usesFontLeading], attributes: [.font: font])
        let line = ceil(font.ascender - font.descender + font.leading)
        let height = min(ceil(rect.height), line * CGFloat(Self.maxLines)) + 6
        return NSSize(width: NSView.noIntrinsicMetric, height: max(height, line + 6))
    }

    override func textDidChange(_ notification: Notification) {
        super.textDidChange(notification)
        refit()
    }

    func refit() {
        invalidateIntrinsicContentSize()
        let height = intrinsicContentSize.height
        if height != lastHeight {
            lastHeight = height
            onHeightChange?()
        }
    }
}

/// The small floating window: command field, current status, approval and stop buttons.
final class HUD: NSObject, NSTextFieldDelegate, NSWindowDelegate {
    var onSubmit: ((String) -> Void)?
    var onStop: (() -> Void)?
    var onApproval: ((Bool) -> Void)?
    var onToggleListening: (() -> Void)?

    private let panel: HUDPanel
    private let field = WrappingField()
    private let status = NSTextField(wrappingLabelWithString: "Starting…")
    private let detail = NSTextField(wrappingLabelWithString: "")
    private let approve = NSButton(title: "Allow", target: nil, action: nil)
    private let deny = NSButton(title: "Don't allow", target: nil, action: nil)
    private let stop = NSButton(title: "Stop", target: nil, action: nil)
    private let copyButton = NSButton(title: "Copy", target: nil, action: nil)
    private let dot = NSView()
    private let listenButton = NSButton(title: "Hands-free: off", target: nil, action: nil)
    private let answerView = NSTextView()
    private let answerScroll = NSScrollView()
    private var answerHeight: NSLayoutConstraint!
    private var stack: NSStackView!
    private var answerText = ""
    private static let maxAnswerHeight: CGFloat = 340

    override init() {
        panel = HUDPanel(
            contentRect: NSRect(x: 0, y: 0, width: 380, height: 132),
            styleMask: [.nonactivatingPanel, .titled, .closable, .miniaturizable, .fullSizeContentView],
            backing: .buffered, defer: false
        )
        super.init()
        panel.title = "Skyfall"
        panel.delegate = self
        panel.isReleasedWhenClosed = false
        panel.titleVisibility = .hidden
        panel.titlebarAppearsTransparent = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = true
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]

        field.placeholderString = "Tell Skyfall what to do"
        field.usesSingleLineMode = false
        field.cell?.wraps = true
        field.cell?.isScrollable = false
        field.lineBreakMode = .byWordWrapping
        field.maximumNumberOfLines = WrappingField.maxLines
        field.setContentCompressionResistancePriority(.required, for: .vertical)
        field.onHeightChange = { [weak self] in self?.fitPanel() }
        field.delegate = self
        field.font = .systemFont(ofSize: 14)
        field.target = self
        field.action = #selector(submit)
        status.font = .systemFont(ofSize: 13, weight: .medium)
        status.maximumNumberOfLines = 2
        detail.font = .systemFont(ofSize: 12)
        detail.textColor = .secondaryLabelColor
        detail.maximumNumberOfLines = 3
        for (button, action) in [(approve, #selector(allow)), (deny, #selector(disallow)), (stop, #selector(stopTapped)), (copyButton, #selector(copyAnswer)), (listenButton, #selector(toggleListening))] {
            button.target = self
            button.action = action
            button.bezelStyle = .rounded
            button.controlSize = .small
        }
        approve.keyEquivalent = ""
        let buttons = NSStackView(views: [listenButton, stop, deny, approve, copyButton])
        buttons.orientation = .horizontal

        // A finished task's answer can run to many lines, so it gets its own scrolling, selectable area.
        answerView.isEditable = false
        answerView.isSelectable = true
        answerView.drawsBackground = false
        answerView.textContainerInset = NSSize(width: 0, height: 2)
        answerView.isVerticallyResizable = true
        answerView.autoresizingMask = [.width]
        answerView.textContainer?.widthTracksTextView = true
        answerScroll.documentView = answerView
        answerScroll.hasVerticalScroller = true
        answerScroll.drawsBackground = false
        answerScroll.borderType = .noBorder
        answerScroll.isHidden = true
        copyButton.isHidden = true
        answerHeight = answerScroll.heightAnchor.constraint(equalToConstant: 60)

        dot.wantsLayer = true
        dot.layer?.cornerRadius = 4.5
        dot.layer?.backgroundColor = NSColor.tertiaryLabelColor.cgColor
        dot.translatesAutoresizingMaskIntoConstraints = false
        let statusRow = NSStackView(views: [dot, status])
        statusRow.orientation = .horizontal
        statusRow.alignment = .firstBaseline
        statusRow.spacing = 7
        NSLayoutConstraint.activate([dot.widthAnchor.constraint(equalToConstant: 9), dot.heightAnchor.constraint(equalToConstant: 9)])
        let stack = NSStackView(views: [field, statusRow, answerScroll, detail, buttons])
        self.stack = stack
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 6
        stack.edgeInsets = NSEdgeInsets(top: 26, left: 14, bottom: 12, right: 14)
        stack.translatesAutoresizingMaskIntoConstraints = false
        let content = NSVisualEffectView()
        content.material = .hudWindow
        content.state = .active
        content.addSubview(stack)
        // The logo and name, in the middle of the title bar.
        let logo = NSImageView()
        if let mark = Bundle.main.image(forResource: "MenuBarIcon")?.copy() as? NSImage {
            mark.isTemplate = true
            logo.image = mark
            logo.contentTintColor = .labelColor
        } else {
            logo.isHidden = true  // run straight from the Swift build, without the app's resources
        }
        logo.imageScaling = .scaleProportionallyUpOrDown
        logo.setAccessibilityElement(false)  // the name beside it says the same
        let name = NSTextField(labelWithString: "Skyfall")
        name.font = .systemFont(ofSize: 12, weight: .medium)
        name.textColor = .secondaryLabelColor
        let title = NSStackView(views: [logo, name])
        title.orientation = .horizontal
        title.spacing = 4
        title.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(title)
        panel.contentView = content
        NSLayoutConstraint.activate([
            logo.widthAnchor.constraint(equalToConstant: 16),
            logo.heightAnchor.constraint(equalToConstant: 16),
            title.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            title.centerYAnchor.constraint(equalTo: content.topAnchor, constant: 15),
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            field.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -28),
            answerScroll.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -28),
            answerHeight,
        ])
        listenButton.isHidden = true
        setMode(.idle)
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            panel.setFrameTopLeftPoint(NSPoint(x: f.maxX - 396, y: f.maxY - 12))
        }
    }

    enum Mode { case idle, running, approval }

    /// The user closed or minimised the panel. It stays out of the way until something needs them.
    private var hiddenByUser: Bool { closedByUser || panel.isMiniaturized }
    private var closedByUser = false

    func show() { panel.orderFrontRegardless() }

    /// Bring the panel back, for an approval, a finished answer, or when asked for from the menu bar.
    func reveal() {
        closedByUser = false
        if panel.isMiniaturized { panel.deminiaturize(nil) }
        panel.orderFrontRegardless()
    }

    /// Closing hides the panel; Skyfall keeps running in the menu bar.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        closedByUser = true
        panel.orderOut(nil)
        return false
    }

    /// Give the command field keyboard focus (from the menu bar item or the hotkey).
    func focusInput() {
        reveal()
        panel.allowsKey = true
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(field)
    }

    /// Hand keyboard focus back to whichever app the user was in.
    func releaseFocus() {
        panel.allowsKey = false
        guard !hiddenByUser else { return }
        panel.orderOut(nil)
        panel.orderFrontRegardless()
    }

    /// What Skyfall is doing right now, shown as the colour of the dot next to the status line.
    enum Activity { case idle, listening, thinking, acting, waiting, problem }

    func setActivity(_ activity: Activity) {
        let colour: NSColor
        switch activity {
        case .idle: colour = .tertiaryLabelColor
        case .listening: colour = .systemBlue
        case .thinking: colour = .systemOrange
        case .acting: colour = .systemGreen
        case .waiting: colour = .systemYellow
        case .problem: colour = .systemRed
        }
        dot.layer?.backgroundColor = colour.cgColor
    }

    /// The two approval buttons double as "I did it" and "Skip" in guide mode.
    func setApprovalTitles(allow: String, deny denyTitle: String) {
        approve.title = allow
        deny.title = denyTitle
    }

    func setMode(_ mode: Mode) {
        field.isEnabled = mode == .idle
        stop.isHidden = mode == .idle
        approve.isHidden = mode != .approval
        deny.isHidden = mode != .approval
        if mode == .idle { panel.allowsKey = true }
    }

    func setStatus(_ text: String, detail detailText: String = "") {
        status.stringValue = text
        detail.stringValue = detailText
        answerScroll.isHidden = true
        copyButton.isHidden = true
        fitPanel()
    }

    /// Show a finished task's answer in full, with a way to copy it.
    func showAnswer(_ text: String, title: String, detail detailText: String) {
        status.stringValue = title
        detail.stringValue = detailText
        answerText = text
        let base: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        let rendered: NSMutableAttributedString
        if let md = try? AttributedString(markdown: text, options: options) {
            // Keep the model's bold and italics; everything else is shown as written.
            rendered = NSMutableAttributedString(string: String(md.characters), attributes: base)
            var offset = 0
            for run in md.runs {
                let length = String(md[run.range].characters).utf16.count
                if let intent = run.inlinePresentationIntent, intent.contains(.stronglyEmphasized) {
                    rendered.addAttribute(.font, value: NSFont.boldSystemFont(ofSize: 13), range: NSRange(location: offset, length: length))
                }
                offset += length
            }
        } else {
            rendered = NSMutableAttributedString(string: text, attributes: base)
        }
        answerView.textStorage?.setAttributedString(rendered)
        answerScroll.isHidden = false
        copyButton.isHidden = false
        copyButton.title = "Copy"
        // Size to the text, up to a limit; beyond that it scrolls.
        let width = panel.frame.width - 28
        answerView.frame.size.width = width
        if let container = answerView.textContainer, let layout = answerView.layoutManager {
            container.containerSize = NSSize(width: width, height: .greatestFiniteMagnitude)
            layout.ensureLayout(for: container)
            answerHeight.constant = min(Self.maxAnswerHeight, ceil(layout.usedRect(for: container).height) + 6)
        }
        answerView.scrollToBeginningOfDocument(nil)
        fitPanel()
    }

    /// Resize the panel to its content, keeping the top-left corner where the user put it.
    private func fitPanel() {
        guard let stack else { return }
        stack.layoutSubtreeIfNeeded()
        let height = max(110, stack.fittingSize.height)
        var frame = panel.frame
        let newFrame = panel.frameRect(forContentRect: NSRect(x: 0, y: 0, width: 380, height: height))
        frame.origin.y += frame.height - newFrame.height
        frame.size = newFrame.size
        panel.setFrame(frame, display: true)
    }

    @objc private func copyAnswer() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(answerText, forType: .string)
        copyButton.title = "Copied"
    }

    @objc private func submit() {
        let text = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        field.stringValue = ""
        field.refit()
        onSubmit?(text)
    }

    /// Show whether hands-free listening is on, or hide the control when voice is unavailable.
    func setListening(_ on: Bool, available: Bool = true) {
        listenButton.isHidden = !available
        listenButton.title = on ? "Hands-free: on" : "Hands-free: off"
        fitPanel()
    }

    @objc private func toggleListening() { onToggleListening?() }
    @objc private func allow() { onApproval?(true) }
    @objc private func disallow() { onApproval?(false) }
    @objc private func stopTapped() { onStop?() }
}
