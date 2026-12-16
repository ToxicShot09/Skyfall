// Toolchain and permission probe: confirms the frameworks Skyfall needs
// compile with Command Line Tools alone, and reports the three macOS grants.
import AVFoundation
import ApplicationServices
import CoreGraphics
import ScreenCaptureKit

print("screen recording granted: \(CGPreflightScreenCaptureAccess())")
print("accessibility granted:    \(AXIsProcessTrusted())")
print("microphone status:        \(AVCaptureDevice.authorizationStatus(for: .audio).rawValue) (3 = granted)")

do {
    let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
    for d in content.displays {
        print("display \(d.displayID): \(d.width)x\(d.height) points, frame \(d.frame)")
    }
} catch {
    print("ScreenCaptureKit query failed: \(error.localizedDescription)")
}
if let main = NSScreen.main {
    print("main screen: \(main.frame.size) points, scale \(main.backingScaleFactor)")
}
