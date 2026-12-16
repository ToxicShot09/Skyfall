import SwiftUI

/// The floating panel: one card that changes shape to show only what matters right now.
struct PanelView: View {
    @ObservedObject var model: PanelModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ZStack(alignment: .topLeading) {
            if model.tucked {
                DragHandle(label: "Show Skyfall", onClick: { model.onTuck(false) }).frame(width: Style.orb, height: Style.orb)
            } else {
                card
                    // The old card is gone before the new one comes, so their words never overlap.
                    .id(card(for: model.phase))
                    .transition(swap)
                    .padding(Style.pad)
                    .frame(width: Style.width, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .background(GeometryReader { box in
                        Color.clear
                            .onAppear { model.onHeight(box.size.height) }
                            .onChange(of: box.size.height) { _, height in model.onHeight(height) }
                    })
                    .transition(swap)
            }
            // One mark for every card and for the small button: it stays while everything round it changes.
            MarkView(motion: model.motion, meter: model.meter, colour: model.tone ?? Style.ink, size: model.tucked ? 30 : 24)
                .offset(x: model.tucked ? 13 : Style.pad, y: model.tucked ? 13 : Style.pad + 1)
                .allowsHitTesting(false)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(alignment: .topLeading) { light }
        .foregroundStyle(Style.ink)
        .animation(reduceMotion ? nil : .smooth(duration: 0.3), value: model.phase)
        .animation(reduceMotion ? nil : .smooth(duration: 0.3), value: model.tucked)
        .animation(reduceMotion ? nil : .smooth(duration: 0.26), value: model.showSteps)
        .animation(reduceMotion ? nil : .smooth(duration: 0.26), value: model.steps)
        .animation(reduceMotion ? nil : .smooth(duration: 0.2), value: model.focused)
        .animation(reduceMotion ? nil : .smooth(duration: 0.2), value: model.notice)
    }

    /// The state's colour falls on the glass from where the mark is.
    private var light: some View {
        RadialGradient(colors: [model.light.opacity(0.30), .clear], center: UnitPoint(x: 0, y: 0), startRadius: 0, endRadius: 230)
            .frame(width: Style.width, height: 230)
            .allowsHitTesting(false)
    }

    private var swap: AnyTransition {
        guard !reduceMotion else { return .identity }
        return .asymmetric(
            insertion: .opacity.combined(with: .offset(y: 4)).animation(.easeOut(duration: 0.24).delay(0.07)),
            removal: .opacity.animation(.easeOut(duration: 0.07)))
    }

    /// States that share a card, so going between them changes the card instead of replacing it.
    private func card(for phase: PanelModel.Phase) -> Int {
        switch phase {
        case .setup: return 0
        case .starting: return 1
        case .ready: return 2
        case .listening, .transcribing: return 3
        case .working, .paused: return 4
        case .approval, .guide: return 5
        case .done, .stopped: return 6
        case .failed: return 7
        }
    }

    @ViewBuilder private var card: some View {
        VStack(alignment: .leading, spacing: 12) {
            switch model.phase {
            case .setup: SetupCard(model: model)
            case .starting: StartingCard(model: model)
            case .ready: ReadyCard(model: model)
            case .listening, .transcribing: ListeningCard(model: model)
            case .working, .paused: WorkingCard(model: model)
            case .approval, .guide: ApprovalCard(model: model)
            case .done, .stopped: FinishedCard(model: model)
            case .failed: FailedCard(model: model)
            }
        }
    }
}

/// The mark, a title, and buttons on the right. The same place in every state, so the eye can stay there.
struct CardHeader<Buttons: View>: View {
    @ObservedObject var model: PanelModel
    let title: String
    var strong = false
    @ViewBuilder var buttons: Buttons

    var body: some View {
        HStack(spacing: 10) {
            Color.clear.frame(width: 24, height: 24)  // where `PanelView` draws the mark
            Text(title)
                .font(.system(size: 13, weight: strong ? .semibold : .medium))
                .foregroundStyle(model.tone ?? (strong ? Style.ink : Style.quiet))
                .lineLimit(1)
                .contentTransition(.opacity)
            Spacer(minLength: 8)
            HStack(spacing: 2) { buttons }.padding(.trailing, -5)
        }
        .frame(height: 26)
        .background(DragHandle().padding(-Style.pad))
        .accessibilityElement(children: .contain)
    }
}

/// Put the panel away: as a small button, or altogether.
private struct AwayButtons: View {
    let model: PanelModel
    var body: some View {
        IconButton(symbol: "ellipsis", label: "Menu") { model.onMenu() }
        IconButton(symbol: "minus", label: "Shrink to a button") { model.onTuck(true) }
        IconButton(symbol: "xmark", label: "Hide") { model.onHide() }
    }
}

/// The field with its button: microphone while it is empty, send once there is something to send.
private struct CommandBar: View {
    @ObservedObject var model: PanelModel
    let placeholder: String

    var body: some View {
        HStack(alignment: .bottom, spacing: 8) {
            CommandField(model: model, placeholder: placeholder).padding(.vertical, 12)
            Group {
                if !model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    IconButton(symbol: "arrow.up", label: "Send", size: 30, solid: true) { model.submit() }
                } else if model.voiceReady {
                    IconButton(symbol: model.handsFree ? "mic.fill" : "mic", label: model.handsFree ? "Stop listening hands-free" : "Listen hands-free", size: 30) { model.onHandsFree() }
                }
            }
            .padding(.bottom, 6)
        }
        .padding(.leading, 14)
        .padding(.trailing, 7)
        .background(shape.fill(Style.well))
        .overlay(shape.strokeBorder(model.focused ? Style.quiet : Style.line))
    }

    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: 14, style: .continuous) }
}

private struct ReadyCard: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        CardHeader(model: model, title: model.handsFree ? "Listening for you" : "Skyfall") { AwayButtons(model: model) }
        CommandBar(model: model, placeholder: "What should I do?")
        Notice(model: model)
        if model.focused, model.draft.isEmpty { ideas }
        HStack(spacing: 6) {
            ModeMenu(model: model)
            if let app = model.background {
                Text("in").font(.system(size: 12)).foregroundStyle(Style.quiet).padding(.leading, 2)
                Image(nsImage: app.icon).resizable().frame(width: 16, height: 16)
                Text(app.name).font(.system(size: 12, weight: .medium)).foregroundStyle(Style.quiet).lineLimit(1)
                    .help("Background mode: Skyfall stays in this app and leaves your pointer and keyboard alone")
            }
            Spacer(minLength: 4)
            if model.voiceReady, !model.handsFree, model.background == nil {
                Text("Hold").foregroundStyle(Style.quiet)
                KeyCap(name: "right ⌥")
                Text("to talk").foregroundStyle(Style.quiet)
            } else if model.handsFree {
                Text("Just say it").foregroundStyle(Style.quiet)
            }
        }
        .font(.system(size: 12))
        .frame(height: 20)
    }

    /// What was asked before, or what one could ask.
    private var ideas: some View {
        VStack(alignment: .leading, spacing: 0) {
            if model.recents.isEmpty {
                ForEach(PanelModel.suggestions, id: \.text) { idea in IdeaRow(symbol: idea.symbol, text: idea.text) { model.draft = idea.text } }
            } else {
                ForEach(model.recents.prefix(3), id: \.self) { task in IdeaRow(symbol: "clock.arrow.circlepath", text: task) { model.draft = task } }
            }
        }
        .padding(.horizontal, -8)
        .padding(.vertical, -4)
        .transition(.opacity)
    }
}

/// One line about something that just happened. It goes away by itself.
private struct Notice: View {
    @ObservedObject var model: PanelModel
    var body: some View {
        if !model.notice.isEmpty {
            Text(model.notice).font(.system(size: 12)).foregroundStyle(Style.quiet)
                .fixedSize(horizontal: false, vertical: true)
                .transition(.opacity)
        }
    }
}

private struct IdeaRow: View {
    let symbol: String
    let text: String
    let action: () -> Void
    @StateObject private var hover = Hover()

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: symbol).font(.system(size: 12)).foregroundStyle(Style.quiet).frame(width: 18)
                Text(text).font(.system(size: 13)).foregroundStyle(hover.on ? Style.ink : Style.quiet).lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 8)
            .frame(height: 30)
            .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(hover.on ? Style.hover : .clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(Press())
        .onHover { hover.on = $0 }
    }
}

private struct ModeMenu: View {
    @ObservedObject var model: PanelModel
    var body: some View {
        Menu {
            ForEach(PanelModel.modes, id: \.id) { mode in
                Toggle(isOn: Binding(get: { model.mode == mode.id }, set: { _ in model.onMode(mode.id) })) {
                    Text(mode.name)
                    Text(mode.about)
                }
            }
        } label: {
            HStack(spacing: 4) {
                Text(model.modeName).font(.system(size: 12, weight: .medium))
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 8, weight: .semibold)).foregroundStyle(Style.quiet)
            }
            .foregroundStyle(Style.ink)
            .frame(height: 20)
            .contentShape(Rectangle())
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("How much Skyfall does by itself")
        .accessibilityLabel("Mode: \(model.modeName)")
    }
}

private struct ListeningCard: View {
    @ObservedObject var model: PanelModel
    private var writing: Bool { model.phase == .transcribing }

    var body: some View {
        CardHeader(model: model, title: writing ? "Writing it down" : "Listening", strong: true) { EmptyView() }
        Text(model.transcript.isEmpty ? (writing ? " " : "Say what you want done") : model.transcript)
            .font(.system(size: 18, weight: .regular))
            .foregroundStyle(model.transcript.isEmpty ? Style.quiet : Style.ink)
            .lineSpacing(2)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentTransition(.interpolate)
        HStack(spacing: 16) {
            Waveform(meter: model.meter, colour: Style.listening).frame(height: 28).opacity(writing ? 0.35 : 1)
            Text(writing ? "One moment" : model.handsFree ? "Pause to send" : "Let go to send")
                .font(.system(size: 12)).foregroundStyle(Style.quiet).fixedSize()
        }
    }
}

private struct WorkingCard: View {
    @ObservedObject var model: PanelModel
    private var paused: Bool { model.phase == .paused }

    var body: some View {
        CardHeader(model: model, title: model.stopping ? "Stopping" : paused ? "Paused" : "Working", strong: true) {
            if !model.stopping {
                if !paused { IconButton(symbol: "pause.fill", label: "Pause, and say what to do differently", size: 28) { model.onPause() } }
                if !paused { IconButton(symbol: "stop.fill", label: "Stop (Esc twice)", size: 28) { model.onStop() } }
            }
            IconButton(symbol: "minus", label: "Shrink to a button", size: 28) { model.onTuck(true) }
        }
        Text(model.task)
            .font(.system(size: 15, weight: .medium))
            .lineLimit(model.showSteps ? 6 : 2)
            .fixedSize(horizontal: false, vertical: true)
        if paused {
            CommandBar(model: model, placeholder: "Do something differently?")
            HStack(spacing: 8) {
                WordButton(title: "Carry on", symbol: "play.fill", solid: model.draft.isEmpty) { model.draft.isEmpty ? model.onResume() : model.submit() }
                WordButton(title: "Stop", symbol: "stop.fill") { model.onStop() }
            }
        } else {
            progress
            HStack(spacing: 4) {
                StepsToggle(model: model) {
                    HStack(spacing: 6) {
                        Text("Step \(max(model.stepCount, 1))")
                        Text("·")
                        Elapsed(since: model.startedAt)
                    }
                }
                Spacer()
                KeyCap(name: "esc")
                KeyCap(name: "esc")
                Text("to stop")
            }
            .font(.system(size: 12))
            .foregroundStyle(Style.quiet)
        }
    }

    /// The last step done and what is happening now. Opened up, all of them.
    private var progress: some View {
        VStack(alignment: .leading, spacing: 8) {
            if model.showSteps {
                Fitted(limit: 190, follow: model.steps.count) { StepList(steps: finished) }
            } else if let last = finished.last {
                StepRow(symbol: "checkmark", text: last.text, tone: Style.quiet).id(last.id)
            }
            if model.acting, let now = model.steps.last {
                StepRow(symbol: now.symbol, text: now.text, tone: Style.ink, strong: true).id("now\(now.id)")
            } else {
                StepRow(symbol: "eye", text: model.steps.isEmpty ? "Looking at your screen" : "Choosing the next step", tone: Style.ink)
                    .modifier(Waiting())
                    .id("thinking")
            }
        }
    }

    private var finished: [PanelModel.Step] { model.acting ? Array(model.steps.dropLast()) : model.steps }
}

/// The words breathe while there is nothing new to say, so it never looks stuck.
private struct Waiting: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    func body(content: Content) -> some View {
        if reduceMotion { content } else {
            TimelineView(.animation(minimumInterval: 1 / 15)) { time in
                content.opacity(0.78 + 0.22 * cos(time.date.timeIntervalSinceReferenceDate * 2.6))
            }
        }
    }
}

private struct StepRow: View {
    let symbol: String
    let text: String
    let tone: Color
    var strong = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: symbol).font(.system(size: 11, weight: .semibold)).frame(width: 18)
            Text(text).font(.system(size: 13, weight: strong ? .medium : .regular)).lineLimit(2).fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(tone)
        .frame(maxWidth: .infinity, alignment: .leading)
        .transition(.opacity)
    }
}

private struct StepList: View {
    let steps: [PanelModel.Step]
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(steps) { StepRow(symbol: $0.symbol, text: $0.text, tone: Style.quiet) }
        }
    }
}

private struct StepsToggle<Label: View>: View {
    @ObservedObject var model: PanelModel
    @ViewBuilder var label: Label
    var body: some View {
        Button { model.showSteps.toggle() } label: {
            HStack(spacing: 5) {
                Image(systemName: "chevron.right").font(.system(size: 9, weight: .bold)).rotationEffect(.degrees(model.showSteps ? 90 : 0))
                label.monospacedDigit()
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(Press())
        .help(model.showSteps ? "Hide the steps" : "Show every step")
        .disabled(model.steps.isEmpty)
    }
}

private struct Elapsed: View {
    let since: Date
    var body: some View {
        TimelineView(.periodic(from: since, by: 1)) { time in
            Text(Self.text(time.date.timeIntervalSince(since))).monospacedDigit()
        }
    }

    static func text(_ seconds: TimeInterval) -> String {
        let s = max(0, Int(seconds))
        return s < 60 ? "\(s) s" : "\(s / 60) min \(s % 60) s"
    }
}

private struct ApprovalCard: View {
    @ObservedObject var model: PanelModel
    private var guide: Bool { model.phase == .guide }

    var body: some View {
        CardHeader(model: model, title: guide ? "Your turn" : "Needs your OK", strong: true) {
            QuietButton(title: "Stop task") { model.onStop() }.padding(.trailing, 5)
        }
        // Always the whole of it: nobody should have to agree to something they cannot read.
        Fitted(limit: 260) {
            Text(model.question).font(.system(size: 16, weight: .medium)).lineSpacing(2)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .textSelection(.enabled)
        }
        Text(model.reason).font(.system(size: 12)).foregroundStyle(Style.quiet).fixedSize(horizontal: false, vertical: true)
        HStack(spacing: 8) {
            WordButton(title: guide ? "Skip" : "Don’t allow", wide: true) { model.onAnswer(false) }
            WordButton(title: guide ? "I did it" : "Allow", solid: true, wide: true) { model.onAnswer(true) }
        }
        .padding(.top, 4)
    }
}

private struct FinishedCard: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        CardHeader(model: model, title: model.title, strong: true) {
            if !model.answer.isEmpty {
                IconButton(symbol: model.copied ? "checkmark" : "doc.on.doc", label: model.copied ? "Copied" : "Copy the answer") { model.copyAnswer() }
            }
            AwayButtons(model: model)
        }
        if !model.task.isEmpty {
            Text(model.task).font(.system(size: 12)).foregroundStyle(Style.quiet).lineLimit(2).fixedSize(horizontal: false, vertical: true)
        }
        if !model.detail.isEmpty {
            Text(model.detail).font(.system(size: 14)).fixedSize(horizontal: false, vertical: true)
        }
        if !model.answer.isEmpty { Fitted(limit: 340) { AnswerView(text: model.answer) } }
        if model.showSteps, !model.steps.isEmpty { Fitted(limit: 190) { StepList(steps: model.steps) } }
        Notice(model: model)
        HStack(spacing: 16) {
            if !model.summary.isEmpty {
                StepsToggle(model: model) { Text(model.summary) }.help(model.speed)
            }
            Spacer(minLength: 0)
            if !model.task.isEmpty { QuietButton(title: "Run again", symbol: "arrow.clockwise") { model.onSubmit(model.task) } }
            QuietButton(title: "Clear") { model.onDismiss() }
        }
        .font(.system(size: 12))
        .foregroundStyle(Style.quiet)
        .frame(height: 20)
        CommandBar(model: model, placeholder: "Ask a follow-up, or something new")
    }
}

private struct FailedCard: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        CardHeader(model: model, title: model.title, strong: true) { AwayButtons(model: model) }
        if !model.detail.isEmpty {
            Fitted(limit: 160) {
                Text(model.detail).font(.system(size: 13)).foregroundStyle(Style.quiet).lineSpacing(2).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        HStack(spacing: 8) {
            if model.canRetry { WordButton(title: "Try again", symbol: "arrow.clockwise", solid: true) { model.onRetry() } }
            WordButton(title: "Open the log", symbol: "doc.text.magnifyingglass") { model.onOpenLog() }
        }
    }
}

private struct StartingCard: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        CardHeader(model: model, title: model.title, strong: true) { AwayButtons(model: model) }
        if !model.detail.isEmpty {
            Text(model.detail).font(.system(size: 12)).foregroundStyle(Style.quiet).fixedSize(horizontal: false, vertical: true)
        }
        if model.queued.isEmpty {
            CommandBar(model: model, placeholder: "Type a task now, it starts when ready")
        } else {
            HStack(spacing: 10) {
                Image(systemName: "clock").font(.system(size: 12, weight: .semibold)).foregroundStyle(Style.quiet)
                Text(model.queued).font(.system(size: 14, weight: .medium)).lineLimit(2)
                Spacer(minLength: 8)
                QuietButton(title: "Change") { model.draft = model.queued; model.queued = ""; model.wantsFocus = true }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Style.well))
        }
    }
}

private struct SetupCard: View {
    @ObservedObject var model: PanelModel

    var body: some View {
        CardHeader(model: model, title: model.permissions.filter { !$0.granted }.count > 1 ? "Two switches to turn on" : "One switch to turn on", strong: true) { AwayButtons(model: model) }
        VStack(spacing: 14) {
            ForEach(model.permissions) { permission in
                HStack(spacing: 12) {
                    Image(systemName: permission.symbol).font(.system(size: 15)).foregroundStyle(Style.ink)
                        .frame(width: 36, height: 36)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Style.well))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(permission.name).font(.system(size: 13, weight: .medium))
                        Text(permission.why).font(.system(size: 12)).foregroundStyle(Style.quiet)
                    }
                    Spacer(minLength: 8)
                    if permission.granted {
                        Image(systemName: "checkmark.circle.fill").font(.system(size: 20)).foregroundStyle(Style.done)
                            .frame(height: 34).transition(.scale(scale: 0.6).combined(with: .opacity))
                            .accessibilityLabel("On")
                    } else {
                        WordButton(title: "Turn on", solid: permission.id == model.permissions.first { !$0.granted }?.id) { model.onAllow(permission) }
                    }
                }
                .accessibilityElement(children: .contain)
            }
        }
        .padding(.vertical, 4)
        HStack(spacing: 4) {
            Text("Still off after you turned it on?").foregroundStyle(Style.quiet)
            QuietButton(title: "Reopen Skyfall") { model.onRelaunch() }.padding(.leading, 8)
        }
        .font(.system(size: 12))
    }
}

/// As tall as its content up to `limit`, then it scrolls. `follow`: keep the end in view as this changes.
private struct Fitted<Content: View>: View {
    let limit: CGFloat
    var follow: Int?
    @ViewBuilder var content: Content
    @StateObject private var measured = Measured()

    final class Measured: ObservableObject { @Published var height: CGFloat = 0 }

    var body: some View {
        ScrollViewReader { reader in
            ScrollView(.vertical) {
                VStack(spacing: 0) {
                    content.frame(maxWidth: .infinity, alignment: .leading)
                    Color.clear.frame(height: 0).id("end")
                }
                .background(GeometryReader { box in
                    Color.clear
                        .onAppear { measured.height = box.size.height }
                        .onChange(of: box.size.height) { _, height in measured.height = height }
                })
            }
            .scrollDisabled(measured.height <= limit)
            .scrollIndicators(measured.height <= limit ? .hidden : .automatic)
            .frame(height: min(measured.height, limit))
            .mask(alignment: .bottom) {  // words fade out at the edge when there is more below
                VStack(spacing: 0) {
                    Color.black
                    if measured.height > limit { LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom).frame(height: 18) }
                }
            }
            .onAppear { if follow != nil { reader.scrollTo("end") } }
            .onChange(of: follow) { _, _ in if follow != nil { withAnimation(.smooth) { reader.scrollTo("end") } } }
        }
    }
}
