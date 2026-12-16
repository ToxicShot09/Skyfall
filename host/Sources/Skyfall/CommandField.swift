import AppKit
import SwiftUI

/// The field where the user types. Wraps onto more lines and grows to fit, up to `maxLines`.
/// Return sends, Option+Return starts a new line, and the up arrow brings back earlier tasks.
struct CommandField: NSViewRepresentable {
    @ObservedObject var model: PanelModel
    let placeholder: String

    static let maxLines = 6
    static let font = NSFont.systemFont(ofSize: 15)

    func makeCoordinator() -> Coordinator { Coordinator(model) }

    func makeNSView(context: Context) -> NSTextField {
        let field = FocusField()
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.font = Self.font
        field.usesSingleLineMode = false
        field.cell?.wraps = true
        field.cell?.isScrollable = false
        field.lineBreakMode = .byWordWrapping
        field.maximumNumberOfLines = Self.maxLines
        field.delegate = context.coordinator
        field.setAccessibilityLabel("Task for Skyfall")
        field.setContentHuggingPriority(.defaultLow, for: .horizontal)
        field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        field.onFocus = { [weak model] in model?.onFocus() }
        model.field = field
        return field
    }

    func updateNSView(_ field: NSTextField, context: Context) {
        model.field = field
        if field.stringValue != model.draft {
            field.stringValue = model.draft
            field.currentEditor()?.selectedRange = NSRange(location: (model.draft as NSString).length, length: 0)
        }
        field.placeholderAttributedString = NSAttributedString(
            string: placeholder, attributes: [.font: Self.font, .foregroundColor: NSColor.secondaryLabelColor])
        if model.wantsFocus {
            DispatchQueue.main.async { [weak model, weak field] in
                guard let model, let field, model.wantsFocus, let window = field.window, window.isKeyWindow else { return }
                model.wantsFocus = false
                window.makeFirstResponder(field)
                field.currentEditor()?.selectedRange = NSRange(location: (field.stringValue as NSString).length, length: 0)
            }
        }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, nsView: NSTextField, context: Context) -> CGSize? {
        let width = proposal.width ?? 200
        guard width > 20, width.isFinite else { return nil }
        let text = model.draft.isEmpty ? " " : model.draft
        let box = (text as NSString).boundingRect(
            with: NSSize(width: width - 4, height: .greatestFiniteMagnitude),
            options: [.usesLineFragmentOrigin, .usesFontLeading], attributes: [.font: Self.font])
        let line = NSLayoutManager().defaultLineHeight(for: Self.font)
        return CGSize(width: width, height: ceil(min(max(box.height, line), line * CGFloat(Self.maxLines))))
    }

    final class Coordinator: NSObject, NSTextFieldDelegate {
        private let model: PanelModel
        private var recalled = -1

        init(_ model: PanelModel) { self.model = model }

        func controlTextDidChange(_ note: Notification) {
            guard let field = note.object as? NSTextField else { return }
            model.draft = field.stringValue
            recalled = -1
        }

        func controlTextDidEndEditing(_ note: Notification) { DispatchQueue.main.async { self.model.onFocus() } }

        func control(_ control: NSControl, textView: NSTextView, doCommandBy command: Selector) -> Bool {
            switch command {
            case #selector(NSResponder.insertNewline(_:)):
                model.submit()
                return true
            case #selector(NSResponder.cancelOperation(_:)):
                if model.draft.isEmpty { model.onEscape() } else { model.draft = "" }
                return true
            case #selector(NSResponder.moveUp(_:)):
                // Only while nothing of the user's own is typed: otherwise the arrow moves through the text.
                guard model.draft.isEmpty || recalled >= 0, recalled + 1 < model.recents.count else { return false }
                recalled += 1
                model.draft = model.recents[recalled]
                return true
            case #selector(NSResponder.moveDown(_:)):
                guard recalled >= 0 else { return false }
                recalled -= 1
                model.draft = recalled < 0 ? "" : model.recents[recalled]
                return true
            default:
                return false
            }
        }
    }

    final class FocusField: NSTextField {
        var onFocus: (() -> Void)?
        override func becomeFirstResponder() -> Bool {
            let took = super.becomeFirstResponder()
            if took { DispatchQueue.main.async { self.onFocus?() } }
            return took
        }
    }
}

/// Lets the panel be dragged by any empty part of it. With `onClick`, a press that does not move is a click.
struct DragHandle: NSViewRepresentable {
    var label: String?
    var onClick: (() -> Void)?

    func makeNSView(context: Context) -> Handle { Handle() }
    func updateNSView(_ view: Handle, context: Context) {
        view.onClick = onClick
        view.toolTip = label
        view.setAccessibilityElement(onClick != nil)
        view.setAccessibilityRole(.button)
        view.setAccessibilityLabel(label)
    }

    final class Handle: NSView {
        var onClick: (() -> Void)?
        private var start: NSPoint?

        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
        override func mouseDown(with event: NSEvent) {
            if onClick == nil { window?.performDrag(with: event) } else { start = event.locationInWindow }
        }
        override func mouseDragged(with event: NSEvent) {
            guard let from = start, hypot(event.locationInWindow.x - from.x, event.locationInWindow.y - from.y) > 3 else { return }
            start = nil
            window?.performDrag(with: event)
        }
        override func mouseUp(with event: NSEvent) {
            if start != nil { onClick?() }
            start = nil
        }
        override func accessibilityPerformPress() -> Bool {
            onClick?()
            return onClick != nil
        }
    }
}
