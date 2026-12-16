import AppKit
import SwiftUI

/// Everything the panel shows. `HUD` changes it, `PanelView` draws it.
final class PanelModel: ObservableObject {
    enum Phase {
        case setup, starting, ready, listening, transcribing, working, paused, approval, guide, done, stopped, failed

        var announcement: String? {
            switch self {
            case .paused: return "Paused"
            case .approval: return "Skyfall needs your OK"
            case .guide: return "Your turn"
            case .done: return "Done"
            case .stopped: return "Stopped"
            case .failed: return "Something went wrong"
            default: return nil
            }
        }
    }

    struct Step: Identifiable, Equatable {
        let id: Int
        let text: String
        let kind: String

        var symbol: String {
            switch kind {
            case "click": return "cursorarrow.click"
            case "write": return "keyboard"
            case "key": return "command"
            case "scroll": return "arrow.up.arrow.down"
            case "open_app": return "macwindow"
            case "open_url": return "safari"
            case "note": return "note.text"
            case "point": return "hand.point.up.left"
            case "drag": return "hand.draw"
            case "wait": return "hourglass"
            case "said": return "quote.bubble"
            default: return "circle"
            }
        }
    }

    /// Something macOS has to allow before Skyfall can work.
    struct Permission: Identifiable, Equatable {
        let id: String  // the page of System Settings
        let name: String
        let why: String
        let symbol: String
        var granted: Bool
    }

    struct App: Equatable {
        let name: String
        let icon: NSImage
    }

    @Published var phase = Phase.starting
    @Published var title = "Starting"
    @Published var detail = ""

    // The field
    @Published var draft = ""
    @Published var focused = false
    @Published var recents: [String] = UserDefaults.standard.stringArray(forKey: "recentTasks") ?? []
    @Published var notice = ""
    /// Waiting for the model to load; it starts by itself when it has.
    @Published var queued = ""
    var wantsFocus = false
    weak var field: NSTextField?

    // The task
    @Published var task = ""
    @Published var steps: [Step] = []
    @Published var acting = false
    @Published var stopping = false
    @Published var showSteps = false
    @Published var startedAt = Date()
    @Published var background: App?
    @Published var question = ""
    @Published var reason = ""

    // How it ended
    @Published var answer = ""
    @Published var summary = ""
    @Published var speed = ""
    @Published var copied = false
    @Published var canRetry = false

    // Voice
    @Published var transcript = ""
    @Published var voiceReady = false
    @Published var handsFree = false
    let meter = VoiceMeter()
    let motion = MarkMotion()

    @Published var mode = "auto"
    @Published var permissions: [Permission] = []
    /// The panel is put away as a small round button.
    @Published var tucked = false

    // What the buttons do
    var onSubmit: (String) -> Void = { _ in }
    var onPause: () -> Void = {}
    var onResume: () -> Void = {}
    var onStop: () -> Void = {}
    var onAnswer: (Bool) -> Void = { _ in }
    var onHandsFree: () -> Void = {}
    var onMode: (String) -> Void = { _ in }
    var onMenu: () -> Void = {}
    var onTuck: (Bool) -> Void = { _ in }
    var onHide: () -> Void = {}
    var onDismiss: () -> Void = {}
    var onEscape: () -> Void = {}
    var onRetry: () -> Void = {}
    var onOpenLog: () -> Void = {}
    var onAllow: (Permission) -> Void = { _ in }
    var onRelaunch: () -> Void = {}
    var onHeight: (CGFloat) -> Void = { _ in }
    var onFocus: () -> Void = {}

    static let modes: [(id: String, name: String, about: String)] = [
        ("auto", "Act for me", "Skyfall does the clicking and typing"),
        ("confirm", "Ask before each step", "Nothing happens until you allow it"),
        ("guide", "Guide me", "Skyfall points, you click"),
    ]
    var modeName: String { Self.modes.first { $0.id == mode }?.name ?? "" }

    static let suggestions: [(text: String, symbol: String)] = [
        ("Explain each setting on this page", "text.bubble"),
        ("Summarise what is on my screen", "text.alignleft"),
        ("Open Notes and start a packing list", "checklist"),
    ]

    func remember(_ task: String) {
        recents.removeAll { $0.caseInsensitiveCompare(task) == .orderedSame }
        recents.insert(task, at: 0)
        recents = Array(recents.prefix(20))
        UserDefaults.standard.set(recents, forKey: "recentTasks")
    }

    func forgetRecents() {
        recents = []
        UserDefaults.standard.removeObject(forKey: "recentTasks")
    }

    func submit() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        draft = ""
        onSubmit(text)
    }

    func copyAnswer() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(answer, forType: .string)
        copied = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { [weak self] in self?.copied = false }
    }

    /// How many things Skyfall did. What the user said in between is in the list too, but is not a step.
    var stepCount: Int { steps.filter { $0.kind != "said" }.count }

    /// The light the state throws on the glass.
    var light: Color {
        switch phase {
        case .listening, .transcribing: return Style.listeningLight
        case .approval, .guide, .setup: return Style.waitingLight
        case .done: return Style.doneLight
        case .failed: return Style.problemLight
        default: return .clear
        }
    }

    /// The colour of the state, or nil for plain ink.
    var tone: Color? {
        switch phase {
        case .listening, .transcribing: return Style.listening
        case .approval, .guide, .setup: return Style.waiting
        case .done: return Style.done
        case .failed: return Style.problem
        default: return nil
        }
    }
}
