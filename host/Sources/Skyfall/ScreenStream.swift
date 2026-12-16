import CoreImage
import CoreMedia
import Foundation
import ScreenCaptureKit

/// A continuous capture of the main display, downscaled for the model.
///
/// ScreenCaptureKit marks each frame as `complete` (pixels changed) or `idle`
/// (nothing changed), which gives "has the screen settled?" for free: the
/// screen is settled once no `complete` frame has arrived for a short while.
final class ScreenStream: NSObject, SCStreamOutput, SCStreamDelegate {
    struct Frame {
        let jpeg: Data
        let width: Int
        let height: Int
    }

    enum CaptureError: LocalizedError {
        case noDisplay
        case noFrame
        var errorDescription: String? {
            switch self {
            case .noDisplay: return "No display found to capture."
            case .noFrame: return "No screen frame arrived. Check the Screen Recording permission."
            }
        }
    }

    private var stream: SCStream?
    private let queue = DispatchQueue(label: "skyfall.capture")
    private let lock = NSLock()
    private var latest: CVPixelBuffer?
    private var lastChange = Date.distantPast
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private(set) var width = 0
    private(set) var height = 0

    /// Start capturing the main display at `targetWidth` pixels wide.
    func start(targetWidth: Int) async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        let mainID = CGMainDisplayID()
        guard let display = content.displays.first(where: { $0.displayID == mainID }) ?? content.displays.first else {
            throw CaptureError.noDisplay
        }
        // Leave Skyfall's own windows out so the model never sees the HUD.
        let me = content.applications.filter { $0.processID == ProcessInfo.processInfo.processIdentifier }
        let filter = SCContentFilter(display: display, excludingApplications: me, exceptingWindows: [])

        let config = SCStreamConfiguration()
        width = targetWidth
        height = Int((Double(targetWidth) * Double(display.height) / Double(display.width)).rounded())
        config.width = width
        config.height = height
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.minimumFrameInterval = CMTime(value: 1, timescale: 15)
        config.queueDepth = 3
        config.showsCursor = true

        let stream = SCStream(filter: filter, configuration: config, delegate: self)
        try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        try await stream.startCapture()
        self.stream = stream
    }

    func stop() {
        stream?.stopCapture { _ in }
        stream = nil
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sampleBuffer.isValid,
              let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = attachments.first?[.status] as? Int,
              let status = SCFrameStatus(rawValue: raw), status == .complete,
              let buffer = sampleBuffer.imageBuffer
        else { return }
        // A blinking caret, the menu bar clock or a small spinner should not count as
        // "the screen is still changing", so only large updates reset the settle timer.
        var changed: CGFloat = 0
        if let rects = attachments.first?[.dirtyRects] as? [NSDictionary] {
            for dict in rects {
                if let r = CGRect(dictionaryRepresentation: dict as CFDictionary) { changed += r.width * r.height }
            }
        } else {
            changed = .greatestFiniteMagnitude  // no detail available: assume it matters
        }
        let significant = changed >= CGFloat(width * height) * Self.significantFraction
        lock.lock()
        latest = buffer
        if significant { lastChange = Date() }
        lock.unlock()
    }

    /// Share of the frame that must change for the screen to count as "still moving".
    private static let significantFraction: CGFloat = 0.03

    /// Wait until the screen has been still for `quiet` seconds (or `timeout` passes), then return it as JPEG.
    ///
    /// `minWait` covers the gap between an input event and the first pixels changing.
    func settledFrame(minWait: TimeInterval = 0.08, quiet: TimeInterval = 0.15, timeout: TimeInterval = 0.8) async throws -> Frame {
        return try encode(try await waitUntilSettled(minWait: minWait, quiet: quiet, timeout: timeout))
    }

    /// Wait until the screen has been still for `quiet` seconds (or `timeout` passes) and return the latest buffer.
    @discardableResult
    func waitUntilSettled(minWait: TimeInterval = 0.08, quiet: TimeInterval = 0.15, timeout: TimeInterval = 0.8) async throws -> CVPixelBuffer {
        let start = Date()
        try? await Task.sleep(nanoseconds: UInt64(minWait * 1e9))
        while true {
            let (buffer, sinceChange) = snapshot()
            let waited = Date().timeIntervalSince(start)
            if let buffer, sinceChange >= quiet || waited >= timeout { return buffer }
            if buffer == nil, waited >= max(timeout, 3) { throw CaptureError.noFrame }
            try? await Task.sleep(nanoseconds: 15_000_000)
        }
    }

    private func snapshot() -> (CVPixelBuffer?, TimeInterval) {
        lock.withLock { (latest, Date().timeIntervalSince(lastChange)) }
    }

    private func encode(_ buffer: CVPixelBuffer) throws -> Frame {
        let image = CIImage(cvPixelBuffer: buffer)
        let space = CGColorSpace(name: CGColorSpace.sRGB)!
        guard let data = ciContext.jpegRepresentation(
            of: image, colorSpace: space,
            options: [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: 0.85]
        ) else { throw CaptureError.noFrame }
        return Frame(jpeg: data, width: CVPixelBufferGetWidth(buffer), height: CVPixelBufferGetHeight(buffer))
    }
}
