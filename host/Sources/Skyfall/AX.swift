import AppKit
import ApplicationServices

/// What macOS accessibility reports under a screen point: the control itself, not just pixels.
struct AXTarget {
    let element: AXUIElement
    let pid: pid_t
    let role: String
    let label: String
    /// A control that can be activated directly, without a mouse click.
    let pressable: Bool
    /// A field that takes typed text.
    let editable: Bool
    let secure: Bool
    /// Where the control is on screen (global coordinates, top-left origin), if it says.
    let frame: CGRect?

    /// Short description for messages and the safety check, e.g. `button "Send"`.
    var summary: String {
        let name = AX.plainRole(role, secure: secure)
        return label.isEmpty ? name : "\(name) \"\(label)\""
    }
}

/// Reads and acts on controls through the accessibility API, so Skyfall can press a
/// button without moving the pointer and can know what it is really about to press.
enum AX {
    private static let pressRoles: Set<String> = [
        "AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuBarItem",
        "AXPopUpButton", "AXMenuButton", "AXDisclosureTriangle", "AXDockItem",
    ]
    private static let textRoles: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"]

    static func plainRole(_ role: String, secure: Bool) -> String {
        if secure { return "password field" }
        switch role {
        case "AXButton", "AXMenuButton", "AXPopUpButton": return "button"
        case "AXLink": return "link"
        case "AXCheckBox": return "checkbox"
        case "AXRadioButton": return "tab or option"
        case "AXMenuItem", "AXMenuBarItem": return "menu item"
        case "AXTextField", "AXSearchField", "AXComboBox", "AXTextArea": return "text field"
        case "AXDockItem": return "Dock item"
        case "AXStaticText": return "text"
        case "AXImage": return "image"
        default: return role.hasPrefix("AX") ? String(role.dropFirst(2)).lowercased() : role
        }
    }

    private static func string(_ element: AXUIElement, _ attribute: String) -> String? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, attribute as CFString, &value) == .success else { return nil }
        return value as? String
    }

    private static func parent(_ element: AXUIElement) -> AXUIElement? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, kAXParentAttribute as CFString, &value) == .success,
              let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return (value as! AXUIElement)
    }

    private static func canPress(_ element: AXUIElement) -> Bool {
        var names: CFArray?
        guard AXUIElementCopyActionNames(element, &names) == .success, let list = names as? [String] else { return false }
        return list.contains(kAXPressAction as String)
    }

    private static func label(of element: AXUIElement, secure: Bool) -> String {
        // Never read what is typed into a password field.
        let candidates = secure
            ? [kAXTitleAttribute, kAXDescriptionAttribute]
            : [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPlaceholderValueAttribute, kAXHelpAttribute]
        for attribute in candidates {
            if let text = string(element, attribute as String)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                return String(text.replacingOccurrences(of: "\n", with: " ").prefix(80))
            }
        }
        return ""
    }

    private static func hit(_ root: AXUIElement, _ p: CGPoint) -> AXUIElement? {
        AXUIElementSetMessagingTimeout(root, 0.4)
        var found: AXUIElement?
        guard AXUIElementCopyElementAtPosition(root, Float(p.x), Float(p.y), &found) == .success else { return nil }
        return found
    }

    private static func frame(of element: AXUIElement) -> CGRect? {
        var position: CFTypeRef?, size: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, kAXPositionAttribute as CFString, &position) == .success,
              AXUIElementCopyAttributeValue(element, kAXSizeAttribute as CFString, &size) == .success,
              let position, let size, CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
        var origin = CGPoint.zero, extent = CGSize.zero
        guard AXValueGetValue(position as! AXValue, .cgPoint, &origin), AXValueGetValue(size as! AXValue, .cgSize, &extent),
              extent.width > 2, extent.height > 2, extent.width < 900, extent.height < 400 else { return nil }
        return CGRect(origin: origin, size: extent)
    }

    /// The app whose window is frontmost at a point, ignoring Skyfall's own windows.
    private static func topmostOtherApp(at p: CGPoint) -> pid_t? {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else { return nil }
        for info in windows {  // front to back
            guard let pid = info[kCGWindowOwnerPID as String] as? pid_t, pid != getpid(),
                  let boundsDict = info[kCGWindowBounds as String] as? NSDictionary,
                  let bounds = CGRect(dictionaryRepresentation: boundsDict), bounds.contains(p),
                  (info[kCGWindowAlpha as String] as? Double ?? 1) > 0.01 else { continue }
            return pid
        }
        return NSWorkspace.shared.frontmostApplication.map(\.processIdentifier).flatMap { $0 == getpid() ? nil : $0 }
    }

    /// The control at a screen point (global coordinates, top-left origin), or nil if accessibility has nothing there.
    ///
    /// `within`: look in this app only, whatever is in front of it at that point (background mode).
    static func target(at p: CGPoint, within app: pid_t? = nil) -> AXTarget? {
        var element = hit(app.map(AXUIElementCreateApplication) ?? AXUIElementCreateSystemWide(), p)
        var pid: pid_t = app ?? 0
        if app == nil, let e = element { AXUIElementGetPid(e, &pid) }
        // Skyfall's own window is hidden from the screenshot, so the model may aim at what is under it.
        if app == nil, element == nil || pid == getpid() {
            guard let owner = topmostOtherApp(at: p) else { return nil }
            element = hit(AXUIElementCreateApplication(owner), p)
            pid = owner
        }
        guard var current = element else { return nil }
        AXUIElementSetMessagingTimeout(current, 0.4)

        // The hit is often a label or icon inside the real control: look a few levels up for it.
        var chosen = current
        var role = string(current, kAXRoleAttribute as String) ?? ""
        var pressable = pressRoles.contains(role) && canPress(current)
        if !pressable, !textRoles.contains(role) {
            for _ in 0..<3 {
                guard let up = parent(current) else { break }
                current = up
                let upRole = string(up, kAXRoleAttribute as String) ?? ""
                if pressRoles.contains(upRole), canPress(up) {
                    chosen = up; role = upRole; pressable = true
                    break
                }
                if upRole == "AXWindow" || upRole == "AXApplication" || upRole == "AXWebArea" { break }
            }
        }
        let secure = (string(chosen, kAXSubroleAttribute as String) ?? "") == "AXSecureTextField"
        return AXTarget(
            element: chosen, pid: pid, role: role, label: label(of: chosen, secure: secure),
            pressable: pressable, editable: textRoles.contains(role), secure: secure,
            // Only for real controls: the frame of a generic container would outline half the window.
            frame: (pressable || textRoles.contains(role)) ? frame(of: chosen) : nil
        )
    }

    /// The controls in the frontmost app's window: what can be pressed or typed into, each with
    /// its kind, name, state and place. The engine numbers them so the model can say "press 12"
    /// instead of aiming at a picture of a button.
    ///
    /// Places are fractions of `screen` (global coordinates, top-left origin). The walk stops at
    /// `limit` controls or after `seconds`, whichever comes first: a web page can hold thousands
    /// of nodes, and each one is a round trip to the other app.
    ///
    /// `pid`: the app to list, when it is not the frontmost one (background mode).
    static func controls(on screen: CGRect, pid: pid_t? = nil, limit: Int = 80, seconds: Double = 0.3) -> [[String: Any]] {
        guard let owner = pid ?? NSWorkspace.shared.frontmostApplication?.processIdentifier, owner != getpid() else { return [] }
        let root = AXUIElementCreateApplication(owner)
        AXUIElementSetMessagingTimeout(root, 0.25)
        func element(_ from: AXUIElement, _ attribute: String) -> AXUIElement? {
            var value: CFTypeRef?
            guard AXUIElementCopyAttributeValue(from, attribute as CFString, &value) == .success,
                  let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
            return (value as! AXUIElement)
        }
        func children(_ of: AXUIElement) -> [AXUIElement] {
            var value: CFTypeRef?
            guard AXUIElementCopyAttributeValue(of, kAXChildrenAttribute as CFString, &value) == .success else { return [] }
            return (value as? [AXUIElement]) ?? []
        }
        guard let window = element(root, kAXFocusedWindowAttribute as String) ?? element(root, kAXMainWindowAttribute as String) else { return [] }
        let visible = (rect(of: window) ?? screen).intersection(screen)

        let deadline = Date().addingTimeInterval(seconds)
        var found: [[String: Any]] = []
        var queue = [window]
        var visited = 0
        while !queue.isEmpty, found.count < limit, visited < 3000, Date() < deadline {
            let node = queue.removeFirst()
            visited += 1
            let role = string(node, kAXRoleAttribute as String) ?? ""
            let isField = textRoles.contains(role)
            if pressRoles.contains(role) || isField {
                let secure = (string(node, kAXSubroleAttribute as String) ?? "") == "AXSecureTextField"
                let name = label(of: node, secure: secure)
                if let frame = rect(of: node), frame.width > 3, frame.height > 3, visible.contains(CGPoint(x: frame.midX, y: frame.midY)),
                   isField || !name.isEmpty {
                    var entry: [String: Any] = [
                        "role": plainRole(role, secure: secure), "label": String(name.prefix(40)),
                        "x": (frame.minX - screen.minX) / screen.width, "y": (frame.minY - screen.minY) / screen.height,
                        "w": frame.width / screen.width, "h": frame.height / screen.height,
                    ]
                    if role == "AXCheckBox" || role == "AXRadioButton" {
                        var value: CFTypeRef?
                        if AXUIElementCopyAttributeValue(node, kAXValueAttribute as CFString, &value) == .success, let on = (value as? NSNumber)?.boolValue {
                            entry["state"] = role == "AXRadioButton" ? (on ? "selected" : "") : (on ? "on" : "off")
                        }
                    }
                    found.append(entry)
                }
                if !isField, role != "AXPopUpButton", role != "AXMenuButton" { continue }  // nothing pressable inside a button
                if isField { continue }
            }
            if role == "AXMenuBar" { continue }
            queue.append(contentsOf: children(node))
        }
        return found
    }

    /// A node's place on screen, whatever its size.
    private static func rect(of element: AXUIElement) -> CGRect? {
        var position: CFTypeRef?, size: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, kAXPositionAttribute as CFString, &position) == .success,
              AXUIElementCopyAttributeValue(element, kAXSizeAttribute as CFString, &size) == .success,
              let position, let size, CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
        var origin = CGPoint.zero, extent = CGSize.zero
        guard AXValueGetValue(position as! AXValue, .cgPoint, &origin), AXValueGetValue(size as! AXValue, .cgSize, &extent) else { return nil }
        return CGRect(origin: origin, size: extent)
    }

    /// What has keyboard focus right now, as far as accessibility can tell.
    struct Focus {
        let element: AXUIElement
        let role: String
        /// A field that takes typed text.
        let editable: Bool
        /// A one-line field (a name, a search box, an address bar), as opposed to a document.
        let singleLine: Bool
        /// The field's current text. Always empty for a password field, which is never read.
        let text: String
    }

    static func focused() -> Focus? {
        let system = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(system, 0.4)
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(system, kAXFocusedUIElementAttribute as CFString, &value) == .success,
              let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        let element = value as! AXUIElement
        AXUIElementSetMessagingTimeout(element, 0.4)
        guard let role = string(element, kAXRoleAttribute as String) else { return nil }
        let secure = (string(element, kAXSubroleAttribute as String) ?? "") == "AXSecureTextField"
        let single = role == "AXTextField" || role == "AXSearchField" || role == "AXComboBox"
        return Focus(
            element: element, role: role, editable: textRoles.contains(role), singleLine: single,
            text: secure ? "" : (string(element, kAXValueAttribute as String) ?? "")
        )
    }

    /// Activate a control directly. Returns false only when it certainly did not happen.
    static func press(_ target: AXTarget) -> Bool {
        AXUIElementSetMessagingTimeout(target.element, 1.0)
        let result = AXUIElementPerformAction(target.element, kAXPressAction as CFString)
        // A press that opens a menu or dialog can time out even though it worked. Clicking again
        // on top of it would undo a toggle, so treat that as done.
        return result == .success || result == .cannotComplete
    }

    /// The element with keyboard focus inside one app, whether or not that app is in front.
    static func focusedElement(in pid: pid_t) -> AXUIElement? {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.4)
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedUIElementAttribute as CFString, &value) == .success,
              let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return (value as! AXUIElement)
    }

    /// What a text element is and holds, or nil if it does not take text.
    static func field(_ element: AXUIElement) -> (singleLine: Bool, secure: Bool, text: String)? {
        guard let role = string(element, kAXRoleAttribute as String), textRoles.contains(role) else { return nil }
        let secure = (string(element, kAXSubroleAttribute as String) ?? "") == "AXSecureTextField"
        return (role != "AXTextArea", secure, secure ? "" : (string(element, kAXValueAttribute as String) ?? ""))
    }

    /// Put text into a field directly, without key presses: at the cursor, or in place of everything.
    /// Returns whether the field then holds the text, since some apps accept the request and ignore it.
    static func insert(_ text: String, into element: AXUIElement, replacing: Bool) -> Bool {
        AXUIElementSetMessagingTimeout(element, 1.0)
        let attribute = replacing ? kAXValueAttribute : kAXSelectedTextAttribute
        guard AXUIElementSetAttributeValue(element, attribute as CFString, text as CFString) == .success else { return false }
        guard let now = string(element, kAXValueAttribute as String) else { return false }
        return replacing ? now == text : now.contains(text)
    }

    /// Put the keyboard focus in a field, and confirm it took.
    static func focus(_ target: AXTarget) -> Bool {
        guard AXUIElementSetAttributeValue(target.element, kAXFocusedAttribute as CFString, kCFBooleanTrue) == .success else { return false }
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(target.element, kAXFocusedAttribute as CFString, &value) == .success else { return false }
        return (value as? Bool) == true
    }
}
