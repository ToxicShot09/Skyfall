import AppKit
import ScreenCaptureKit

/// Background mode: Skyfall works inside one app's window while the user carries on in
/// another. It looks at that window only, even when something is in front of it, and
/// acts on it through accessibility and input sent to that app alone (see `Actuator`),
/// so the pointer and the keyboard focus stay with the user.
enum Background {
    struct Shot {
        let jpeg: Data
        /// Where the window is on screen (global coordinates, top-left origin). The model's
        /// coordinates are fractions of this, not of the display.
        let frame: CGRect
    }

    enum Problem: LocalizedError {
        case noWindow(String)
        case noPicture(String)
        var errorDescription: String? {
            switch self {
            case .noWindow(let app): return "\(app) has no window on this desktop. It may be minimised, closed, or on another Space."
            case .noPicture(let app): return "Could not take a picture of \(app)'s window. Check the Screen Recording permission."
            }
        }
    }

    /// The app's frontmost ordinary window on this desktop, whether or not something covers it.
    static func window(of pid: pid_t) -> (id: CGWindowID, frame: CGRect)? {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else { return nil }
        for info in windows {  // front to back
            guard (info[kCGWindowOwnerPID as String] as? pid_t) == pid,
                  (info[kCGWindowLayer as String] as? Int) == 0,
                  (info[kCGWindowAlpha as String] as? Double ?? 1) > 0.01,
                  let id = info[kCGWindowNumber as String] as? CGWindowID,
                  let boundsDict = info[kCGWindowBounds as String] as? NSDictionary,
                  let bounds = CGRect(dictionaryRepresentation: boundsDict),
                  bounds.width >= 200, bounds.height >= 120 else { continue }
            return (id, bounds)
        }
        return nil
    }

    /// One picture of the app's window, scaled for the model.
    static func capture(pid: pid_t, name: String, targetWidth: Int) async throws -> Shot {
        guard let (id, frame) = window(of: pid) else { throw Problem.noWindow(name) }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let window = content.windows.first(where: { $0.windowID == id }) else { throw Problem.noWindow(name) }
        let config = SCStreamConfiguration()
        // As wide as a full-screen picture would be, but never taller than it is wide: a tall
        // narrow window would otherwise cost far more to read than a whole screen.
        var width = Double(targetWidth), height = width * Double(frame.height / frame.width)
        if height > width { width *= width / height; height = Double(targetWidth) }
        config.width = max(2, Int(width.rounded()))
        config.height = max(2, Int(height.rounded()))
        config.showsCursor = false  // the pointer belongs to the user here, not to the task
        config.ignoreShadowsSingleWindow = true
        let image: CGImage
        do {
            image = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: window), configuration: config)
        } catch {
            throw Problem.noPicture(name)
        }
        guard let jpeg = NSBitmapImageRep(cgImage: image).representation(using: .jpeg, properties: [.compressionFactor: 0.85]) else {
            throw Problem.noPicture(name)
        }
        return Shot(jpeg: jpeg, frame: frame)
    }

    /// A picture taken once the window has stopped changing, or after `timeout`.
    static func settledShot(pid: pid_t, name: String, targetWidth: Int, timeout: TimeInterval = 0.9) async throws -> Shot {
        let start = Date()
        try? await Task.sleep(nanoseconds: 100_000_000)
        var last = try await capture(pid: pid, name: name, targetWidth: targetWidth)
        while Date().timeIntervalSince(start) < timeout {
            try? await Task.sleep(nanoseconds: 120_000_000)
            let next = try await capture(pid: pid, name: name, targetWidth: targetWidth)
            // The same pixels encode to the same bytes, so equal data means nothing moved.
            if next.jpeg == last.jpeg { return next }
            last = next
        }
        return last
    }
}
