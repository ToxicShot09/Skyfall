import AppKit
import CoreGraphics

/// Performs actions on the real desktop with synthetic mouse and keyboard events.
///
/// Coordinates arrive as fractions of the captured frame (0...1) and are mapped
/// to the main display's point space here, so Retina scale never matters.
final class Actuator {
    /// Tag on every event Skyfall posts, so its own Esc presses are not read as the user's abort.
    static let eventTag: Int64 = 0x5359_4641  // "SYFA"

    enum ActuatorError: LocalizedError {
        case unknownKey(String)
        case missing(String)
        case cannotCreateEvent
        case noSuchApp(String)
        var errorDescription: String? {
            switch self {
            case .unknownKey(let k): return "Unknown key “\(k)”."
            case .missing(let f): return "The action is missing “\(f)”."
            case .noSuchApp(let n): return "No application named “\(n)” was found."
            case .cannotCreateEvent: return "Could not create an input event. Check the Accessibility permission."
            }
        }
    }

    private let source = CGEventSource(stateID: .combinedSessionState)
    private let postLock = NSLock()
    private var _lastPost = Date.distantPast
    /// When Skyfall last posted an event. Input seen right after this is treated as Skyfall's own.
    private(set) var lastPost: Date {
        get { postLock.withLock { _lastPost } }
        set { postLock.withLock { _lastPost = newValue } }
    }
    /// Act through accessibility where possible, so the pointer stays where the user left it.
    /// Set SKYFALL_AX=0 to always use the real mouse.
    var useAccessibility = ProcessInfo.processInfo.environment["SKYFALL_AX"] != "0"
    private var lastAXPoint: CGPoint?
    /// The field Skyfall last typed into, so a second run of typing there adds to the first.
    private var lastTyped: AXUIElement?
    /// Roles that certainly do not take typed text. Anything else gets the benefit of the doubt,
    /// since many apps describe their text areas poorly.
    private static let notTextRoles: Set<String> = [
        "AXButton", "AXLink", "AXStaticText", "AXImage", "AXCheckBox", "AXRadioButton", "AXMenuItem",
        "AXMenuBarItem", "AXPopUpButton", "AXWebArea", "AXWindow", "AXGroup", "AXToolbar", "AXScrollArea",
    ]

    /// Type into whatever has focus, with two corrections for mistakes small models make often:
    /// a one-line field that already holds text is cleared first (typing "final.txt" into a field
    /// showing "draft.txt" should not give "final.txtdraft.txt"), and typing with no field
    /// focused is reported rather than passed off as done. Returns what to tell the model.
    private func typeIntoFocus(_ text: String) throws -> String {
        guard useAccessibility, let focus = AX.focused() else {
            try type(text)
            return ""
        }
        var note = ""
        let sameField = lastTyped.map { CFEqual($0, focus.element) } ?? false
        if focus.editable, focus.singleLine, !focus.text.isEmpty, !sameField {
            try press("cmd+a")
            usleep(60_000)
            note = " The field's earlier text “\(String(focus.text.prefix(60)))” was replaced."
        } else if Actuator.notTextRoles.contains(focus.role) {
            note = " Warning: no text field seemed to have keyboard focus, so the text may have gone nowhere. Check the screen; if it is not there, use click_and_write on the field."
        }
        try type(text)
        lastTyped = focus.editable ? focus.element : nil
        return note
    }
    /// Set by the app when the user aborts; checked between events.
    var isAborted: () -> Bool = { false }

    /// Map a fraction of the frame to a point on the main display (global coordinates, top-left origin).
    static func point(x: Double, y: Double, in bounds: CGRect) -> CGPoint {
        let cx = min(max(x, 0), 1), cy = min(max(y, 0), 1)
        // Stay one point inside the edge so the cursor never lands off-screen.
        return CGPoint(
            x: bounds.minX + min(cx * bounds.width, bounds.width - 1),
            y: bounds.minY + min(cy * bounds.height, bounds.height - 1)
        )
    }

    private var bounds: CGRect { CGDisplayBounds(CGMainDisplayID()) }

    func perform(_ a: [String: Any]) throws -> String {
        guard let kind = a["kind"] as? String else { throw ActuatorError.missing("kind") }
        switch kind {
        case "click":
            let p = try point(a, "x", "y")
            let right = (a["button"] as? String) == "right"
            let count = (a["count"] as? Int) ?? 1
            let text = (a["text"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            var did = "Clicked"
            lastTyped = nil  // a click may move the focus, so the next typing starts afresh
            if let how = pressWithoutPointer(at: p, right: right, count: count, wantsText: text != nil) {
                did = how
            } else {
                lastAXPoint = nil
                try click(at: p, right: right, count: count)
            }
            if let text {
                usleep(180_000)  // let the field take focus
                if isAborted() { return "\(did). Typing was stopped by the user." }
                let note = try typeIntoFocus(text)
                if (a["press_enter"] as? Bool) == true { try press("return") }
                return "\(did) and typed.\(note)"
            }
            return "\(did)."
        case "open_app":
            guard let name = a["text"] as? String, !name.isEmpty, !name.contains("/") else { throw ActuatorError.missing("an application name") }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            p.arguments = ["-a", name]
            p.standardError = Pipe()
            try p.run()
            p.waitUntilExit()
            if p.terminationStatus != 0 { throw ActuatorError.noSuchApp(name) }
            return "Opened \(name)."
        case "open_url":
            guard let raw = a["text"] as? String, let url = URL(string: raw),
                  let scheme = url.scheme?.lowercased(), scheme == "https" || scheme == "http"
            else { throw ActuatorError.missing("an http(s) address") }
            guard NSWorkspace.shared.open(url) else { throw ActuatorError.missing("a browser to open the address") }
            return "Opened \(raw)."
        case "write":
            guard let text = a["text"] as? String else { throw ActuatorError.missing("text") }
            let note = try typeIntoFocus(text)
            if (a["press_enter"] as? Bool) == true { try press("return") }
            return "Typed.\(note)"
        case "key":
            guard let keys = a["keys"] as? String else { throw ActuatorError.missing("keys") }
            try press(keys)
            return "Pressed \(keys)."
        case "scroll":
            let p = try point(a, "x", "y")
            try scroll(at: p, direction: (a["direction"] as? String) ?? "down", amount: (a["amount"] as? Int) ?? 3)
            return "Scrolled."
        case "drag":
            try drag(from: try point(a, "x", "y"), to: try point(a, "x2", "y2"))
            return "Dragged."
        case "wait":
            let s = (a["seconds"] as? Double) ?? Double((a["seconds"] as? Int) ?? 1)
            Thread.sleep(forTimeInterval: min(max(s, 0), 5))
            return "Waited."
        default:
            throw ActuatorError.missing("a known kind (got \(kind))")
        }
    }

    /// Where a fraction of the frame lands on screen. Used to look up what is there before acting.
    func screenPoint(x: Double, y: Double) -> CGPoint { Actuator.point(x: x, y: y, in: bounds) }

    /// The display that fractions are measured against (global coordinates, top-left origin).
    var screenBounds: CGRect { bounds }

    /// Try to do a plain left click through accessibility. Returns what was done, or nil to use the mouse.
    private func pressWithoutPointer(at p: CGPoint, right: Bool, count: Int, wantsText: Bool) -> String? {
        guard useAccessibility, !right, count == 1, let target = AX.target(at: p) else { return nil }
        // Pressing the same spot twice in a row means the first press did not do what the model
        // expected, so the second time use a real click.
        if let last = lastAXPoint, hypot(last.x - p.x, last.y - p.y) < 14 { return nil }
        if target.editable {
            // Typed keys go to the frontmost app, so only skip the click when the field is in it.
            guard target.pid == NSWorkspace.shared.frontmostApplication?.processIdentifier, AX.focus(target) else { return nil }
            lastAXPoint = p
            return "Focused the \(target.summary)"
        }
        guard !wantsText, target.pressable, AX.press(target) else { return nil }
        lastAXPoint = p
        return "Pressed the \(target.summary) without moving the pointer"
    }

    private func point(_ a: [String: Any], _ kx: String, _ ky: String) throws -> CGPoint {
        guard let x = (a[kx] as? NSNumber)?.doubleValue else { throw ActuatorError.missing(kx) }
        guard let y = (a[ky] as? NSNumber)?.doubleValue else { throw ActuatorError.missing(ky) }
        return Actuator.point(x: x, y: y, in: bounds)
    }

    // MARK: mouse

    private func post(_ event: CGEvent?) throws {
        guard let event else { throw ActuatorError.cannotCreateEvent }
        event.setIntegerValueField(.eventSourceUserData, value: Actuator.eventTag)
        lastPost = Date()
        event.post(tap: .cghidEventTap)
    }

    private func mouse(_ type: CGEventType, _ p: CGPoint, _ button: CGMouseButton, clickState: Int64 = 1) throws {
        let e = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: p, mouseButton: button)
        e?.setIntegerValueField(.mouseEventClickState, value: clickState)
        try post(e)
    }

    func click(at p: CGPoint, right: Bool, count: Int) throws {
        let button: CGMouseButton = right ? .right : .left
        let down: CGEventType = right ? .rightMouseDown : .leftMouseDown
        let up: CGEventType = right ? .rightMouseUp : .leftMouseUp
        try mouse(.mouseMoved, p, button)
        usleep(20_000)
        for i in 1...max(1, min(count, 3)) {
            try mouse(down, p, button, clickState: Int64(i))
            usleep(15_000)
            try mouse(up, p, button, clickState: Int64(i))
            usleep(40_000)
        }
    }

    func drag(from a: CGPoint, to b: CGPoint) throws {
        try mouse(.mouseMoved, a, .left)
        usleep(30_000)
        try mouse(.leftMouseDown, a, .left)
        usleep(60_000)
        let steps = 12
        for i in 1...steps {
            if isAborted() { break }
            let t = CGFloat(i) / CGFloat(steps)
            try mouse(.leftMouseDragged, CGPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t), .left)
            usleep(12_000)
        }
        // Always release, even on abort, so the button is never left held down.
        try mouse(.leftMouseUp, b, .left)
    }

    func scroll(at p: CGPoint, direction: String, amount: Int) throws {
        try mouse(.mouseMoved, p, .left)
        usleep(20_000)
        let lines = Int32(max(1, min(amount, 10)) * 3)
        var dy: Int32 = 0, dx: Int32 = 0
        switch direction {
        case "up": dy = lines
        case "down": dy = -lines
        case "left": dx = lines
        case "right": dx = -lines
        default: dy = -lines
        }
        try post(CGEvent(scrollWheelEvent2Source: source, units: .line, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0))
    }

    // MARK: keyboard

    func type(_ text: String) throws {
        // Newlines and tabs go as real key presses; apps often ignore them inside a Unicode string.
        var run = ""
        func flush() throws {
            guard !run.isEmpty else { return }
            let units = Array(run.utf16)
            var i = 0
            while i < units.count {
                if isAborted() { return }
                var end = min(i + 20, units.count)
                // Do not split a surrogate pair across two events.
                if end < units.count, UTF16.isLeadSurrogate(units[end - 1]) { end -= 1 }
                let chunk = Array(units[i..<end])
                for down in [true, false] {
                    let e = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down)
                    e?.flags = []
                    e?.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                    try post(e)
                }
                usleep(8_000)
                i = end
            }
            run = ""
        }
        for ch in text {
            if ch == "\n" || ch == "\r\n" {
                try flush(); try press("return")
            } else if ch == "\t" {
                try flush(); try press("tab")
            } else {
                run.append(ch)
            }
        }
        try flush()
    }

    /// Press a key or a combination such as "cmd+shift+n".
    func press(_ combo: String) throws {
        let (code, flags) = try Actuator.parse(combo)
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: down)
            e?.flags = flags
            try post(e)
            usleep(12_000)
        }
    }

    static func parse(_ combo: String) throws -> (CGKeyCode, CGEventFlags) {
        var flags: CGEventFlags = []
        var key: String?
        // "cmd++" means cmd and the plus key.
        let normalised = combo.lowercased().replacingOccurrences(of: " ", with: "").replacingOccurrences(of: "++", with: "+plus")
        for part in normalised.split(separator: "+").map(String.init) {
            switch part {
            case "cmd", "command", "meta", "super", "win": flags.insert(.maskCommand)
            case "ctrl", "control": flags.insert(.maskControl)
            case "opt", "option", "alt": flags.insert(.maskAlternate)
            case "shift": flags.insert(.maskShift)
            case "fn": flags.insert(.maskSecondaryFn)
            default:
                if key != nil { throw ActuatorError.unknownKey(combo) }
                key = part
            }
        }
        guard let key, let code = keyCodes[key] else { throw ActuatorError.unknownKey(key ?? combo) }
        return (code, flags)
    }

    /// ANSI virtual key codes (Carbon `kVK_*`).
    static let keyCodes: [String: CGKeyCode] = {
        var m: [String: CGKeyCode] = [
            "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
            "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
            "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
            "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
            ".": 47, "`": 50,
            "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51,
            "escape": 53, "esc": 53, "forwarddelete": 117, "del": 117,
            "left": 123, "right": 124, "down": 125, "up": 126,
            "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
            "plus": 24, "minus": 27, "equal": 24, "comma": 43, "period": 47, "slash": 44,
            "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
            "f9": 101, "f10": 109, "f11": 103, "f12": 111,
        ]
        for (alias, target) in ["arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down", "page_up": "pageup", "page_down": "pagedown"] {
            m[alias] = m[target]
        }
        return m
    }()
}
