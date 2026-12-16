import AppKit
import SwiftUI

/// The panel's colours, sizes and small controls. `desktop/skyfall_desktop/style.py` holds the same
/// values for Windows and Linux: change both together.
///
/// The panel is ink on glass. Colour appears only when it means something: blue while Skyfall is
/// listening, amber when it needs the user, green when it is done, red when something is wrong.
enum Style {
    static let width: CGFloat = 400
    static let orb: CGFloat = 56
    static let radius: CGFloat = 22
    static let pad: CGFloat = 16

    static let listening = tone(light: (0.00, 0.36, 0.82), dark: (0.40, 0.70, 1.00))
    static let waiting = tone(light: (0.60, 0.33, 0.00), dark: (1.00, 0.70, 0.30))
    static let done = tone(light: (0.05, 0.43, 0.19), dark: (0.36, 0.84, 0.53))
    static let problem = tone(light: (0.74, 0.12, 0.13), dark: (1.00, 0.50, 0.46))

    /// The same colours as light falling on the glass: brighter, since no words are written in them.
    static let listeningLight = tone(light: (0.20, 0.55, 1.00), dark: (0.30, 0.62, 1.00))
    static let waitingLight = tone(light: (1.00, 0.68, 0.12), dark: (1.00, 0.62, 0.20))
    static let doneLight = tone(light: (0.22, 0.80, 0.45), dark: (0.28, 0.80, 0.48))
    static let problemLight = tone(light: (1.00, 0.36, 0.34), dark: (1.00, 0.36, 0.34))

    /// The fill of fields and quiet buttons, and the line round them.
    static let well = tone(light: (1, 1, 1), dark: (1, 1, 1), alpha: (0.62, 0.09))
    static let line = tone(light: (0, 0, 0), dark: (1, 1, 1), alpha: (0.13, 0.15))
    static let hover = tone(light: (0, 0, 0), dark: (1, 1, 1), alpha: (0.07, 0.11))
    /// A main button is solid ink with the paper colour on it.
    static let ink = tone(light: (0.07, 0.07, 0.08), dark: (0.97, 0.97, 0.98))
    static let onInk = tone(light: (1, 1, 1), dark: (0.07, 0.07, 0.08))
    static let quiet = tone(light: (0.07, 0.07, 0.08), dark: (0.97, 0.97, 0.98), alpha: (0.70, 0.72))
    /// Behind the words, so they can be read whatever is under the glass.
    static let paper = tone(light: (0.98, 0.98, 0.985), dark: (0.10, 0.105, 0.12), alpha: (0.66, 0.62))

    private static func tone(light: (Double, Double, Double), dark: (Double, Double, Double), alpha: (Double, Double) = (1, 1)) -> Color {
        Color(nsColor: NSColor(name: nil) { look in
            let night = look.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            let c = night ? dark : light
            return NSColor(srgbRed: c.0, green: c.1, blue: c.2, alpha: night ? alpha.1 : alpha.0)
        })
    }
}

/// Remembers whether the pointer is over a control.
/// (`@State` would do, but its macro is not part of the Command Line Tools, and this app is built without Xcode.)
final class Hover: ObservableObject {
    @Published var on = false
}

/// A small round icon button.
struct IconButton: View {
    let symbol: String
    let label: String
    var size: CGFloat = 26
    var solid = false
    let action: () -> Void
    @StateObject private var hover = Hover()

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: size * 0.45, weight: .semibold))
                .foregroundStyle(solid ? Style.onInk : hover.on ? Style.ink : Style.quiet)
                .frame(width: size, height: size)
                .background(Circle().fill(solid ? Style.ink : hover.on ? Style.hover : .clear))
                .contentShape(Circle())
                .contentTransition(.symbolEffect(.replace))
        }
        .buttonStyle(Press())
        .onHover { hover.on = $0 }
        .help(label)
        .accessibilityLabel(label)
    }
}

/// A button with words on it. One `solid` button at most per card: the thing most people want next.
struct WordButton: View {
    let title: String
    var symbol: String?
    var solid = false
    var wide = false
    let action: () -> Void
    @StateObject private var hover = Hover()

    var body: some View {
        Button(action: action) {
            HStack(spacing: 6) {
                if let symbol { Image(systemName: symbol).font(.system(size: 11, weight: .semibold)) }
                Text(title).font(.system(size: 13, weight: .medium)).lineLimit(1)
            }
            .foregroundStyle(solid ? Style.onInk : Style.ink)
            .padding(.horizontal, 14)
            .frame(maxWidth: wide ? .infinity : nil)
            .frame(height: 34)
            .background(shape.fill(solid ? Style.ink : Style.well))
            .background(shape.fill(hover.on && !solid ? Style.hover : .clear))
            .overlay(shape.strokeBorder(solid ? .clear : Style.line))
            .opacity(solid && hover.on ? 0.86 : 1)
            .contentShape(shape)
        }
        .buttonStyle(Press())
        .onHover { hover.on = $0 }
    }

    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: 11, style: .continuous) }
}

/// A button that looks like text until the pointer is over it.
struct QuietButton: View {
    let title: String
    var symbol: String?
    let action: () -> Void
    @StateObject private var hover = Hover()

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                if let symbol { Image(systemName: symbol).font(.system(size: 10, weight: .semibold)).contentTransition(.symbolEffect(.replace)) }
                Text(title).font(.system(size: 12, weight: .medium)).lineLimit(1)
            }
            .foregroundStyle(hover.on ? Style.ink : Style.quiet)
            .padding(.horizontal, 8)
            .frame(height: 24)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(hover.on ? Style.hover : .clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(Press())
        .onHover { hover.on = $0 }
        .padding(.horizontal, -8)  // so the words line up with the text above and below
    }
}

struct Press: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

/// A key, drawn as one.
struct KeyCap: View {
    let name: String
    var body: some View {
        Text(name)
            .font(.system(size: 11, weight: .medium))
            .foregroundStyle(Style.quiet)
            .padding(.horizontal, 5)
            .frame(height: 18)
            .background(RoundedRectangle(cornerRadius: 5, style: .continuous).fill(Style.well))
            .overlay(RoundedRectangle(cornerRadius: 5, style: .continuous).strokeBorder(Style.line))
    }
}
