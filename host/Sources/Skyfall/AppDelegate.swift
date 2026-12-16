import AppKit
import ApplicationServices
import CoreGraphics

/// Wires the pieces together: HUD <-> engine <-> screen capture and input.
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let hud = HUD()
    private let screen = ScreenStream()
    private let actuator = Actuator()
    private let mic = Mic()
    private var voiceReady = false
    private var talkKeyDown = false
    private var talkStarted = Date.distantPast
    private let listener = VoiceListener()
    private var handsFree = false
    private var hearingSpeech = false
    private let overlay = Overlay()
    private let speaker = Speaker()
    private var steps: [String] = []
    /// auto: act. confirm: ask before every action. guide: point, and let the user act.
    private var mode = UserDefaults.standard.string(forKey: "mode") ?? "auto"
    private var speakReplies = UserDefaults.standard.bool(forKey: "speakReplies")
    private var modeItems: [String: NSMenuItem] = [:]
    private var speakItem: NSMenuItem?
    private var permissionTimer: Timer?
    /// Models offered in the menu. The first is the default.
    private static let models: [(id: String, title: String)] = [
        ("mlx-community/Qwen3.5-4B-4bit", "Qwen 3.5 4B"),
        ("mlx-community/Holo-3.1-4B-4bit", "Holo 3.1 4B: Better at Small Icons"),
        // The 9B was tried and removed: it is more accurate but needs about 12 GB to itself, which
        // stalls a 16 GB Mac. To offer it on larger Macs, add it back here:
        // ("pipenetwork/Holo-3.1-9B-MLX-4bit", "Holo 3.1 9B: More Accurate, Slower (24 GB or more)"),
    ]
    /// A saved choice that is no longer offered is ignored, so a removed model is never loaded again.
    private var modelChoice: String? = {
        let saved = UserDefaults.standard.string(forKey: "model")
        return AppDelegate.models.contains { $0.id == saved } ? saved : nil
    }()
    private var modelItems: [String: NSMenuItem] = [:]
    private var switchingModel = false
    /// Hold this key to talk: the right Option key.
    private static let talkKeyCode: UInt16 = 61
    private let engineProcess = EngineProcess()
    private var engine: EngineClient?
    private var statusItem: NSStatusItem?
    private let work = DispatchQueue(label: "skyfall.actions")

    private var running = false
    /// Whether the engine asked for the list of on-screen controls with each picture.
    private var engineWantsControls = false
    private var pressByName = UserDefaults.standard.bool(forKey: "pressByName")
    private var pressByNameItem: NSMenuItem?
    /// Background mode: work inside one app's window while the user carries on in another.
    private var backgroundMode = UserDefaults.standard.bool(forKey: "backgroundMode")
    private var backgroundItem: NSMenuItem?
    /// The app a background task is working in. Nil when there is none, or the mode is off.
    private var backgroundApp: NSRunningApplication?
    private var backgroundName: String { backgroundApp?.localizedName ?? "the app" }
    private var aborted = false
    private var pendingApproval: Int?
    private var lastEscape = Date.distantPast
    private var monitors: [Any] = []
    private var moveWindowStart = Date.distantPast
    private var moveDistance: CGFloat = 0
    private var stopReason: String?
    private let frameWidth = Int(ProcessInfo.processInfo.environment["SKYFALL_FRAME_WIDTH"] ?? "") ?? 1280

    func applicationDidFinishLaunching(_ notification: Notification) {
        setUpMenuBarItem()
        hud.onSubmit = { [weak self] in self?.submit($0) }
        hud.onStop = { [weak self] in self?.abort() }
        hud.onApproval = { [weak self] in self?.answerApproval($0) }
        hud.onToggleListening = { [weak self] in self?.toggleHandsFree() }
        installListener()
        hud.show()
        actuator.isAborted = { [weak self] in self?.aborted ?? false }
        // A background task that opens another app carries on inside that one.
        actuator.onRetarget = { [weak self] app in
            guard let self, self.backgroundApp != nil else { return }
            self.work(in: app)
            DispatchQueue.main.async { self.hud.setStatus("Working in \(app.localizedName ?? "the app"), in the background") }
        }

        guard checkPermissions() else {
            waitForPermissions()
            return
        }
        permissionsGranted()
    }

    private func permissionsGranted() {
        installAbortHotkey()
        // Off by default: stopping on any touch of the mouse or keyboard got in the way more than it helped.
        if ProcessInfo.processInfo.environment["SKYFALL_STOP_ON_INPUT"] == "1" { installTakeoverMonitor() }
        installTalkKey()
        Task { await self.start() }
    }

    func applicationWillTerminate(_ notification: Notification) {
        engine?.close()
        engineProcess.stop()
        screen.stop()
    }

    // MARK: start-up

    private func checkPermissions() -> Bool {
        var missing: [String] = []
        if !CGPreflightScreenCaptureAccess() {
            CGRequestScreenCaptureAccess()
            missing.append("Screen Recording")
        }
        let prompt = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        if !AXIsProcessTrustedWithOptions(prompt) { missing.append("Accessibility") }
        guard !missing.isEmpty else { return true }
        hud.setStatus(
            "Skyfall needs \(missing.joined(separator: " and "))",
            detail: "I have opened the right page of System Settings. Turn Skyfall on there. If it still says this afterwards, quit and reopen Skyfall."
        )
        hud.setActivity(.waiting)
        hud.setMode(.idle)
        // Take the user straight to the first switch they need.
        let pane = missing[0] == "Accessibility" ? "Privacy_Accessibility" : "Privacy_ScreenCapture"
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") { NSWorkspace.shared.open(url) }
        return false
    }

    /// Carry on by itself once both permissions are in place, without needing a relaunch where macOS allows it.
    private func waitForPermissions() {
        permissionTimer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] timer in
            guard let self else { return timer.invalidate() }
            guard CGPreflightScreenCaptureAccess(), AXIsProcessTrusted() else { return }
            timer.invalidate()
            self.permissionTimer = nil
            self.hud.setStatus("Starting…")
            self.permissionsGranted()
        }
    }

    private func start() async {
        do {
            try await screen.start(targetWidth: frameWidth)
        } catch {
            await MainActor.run { self.hud.setStatus("Could not start", detail: error.localizedDescription) }
            return
        }
        await startEngine()
    }

    private func startEngine() async {
        do {
            let endpoint = try engineProcess.start(model: modelChoice, elements: pressByName)
            let client = EngineClient(url: endpoint.url, token: endpoint.token)
            client.onMessage = { [weak self] message in DispatchQueue.main.async { self?.handle(message) } }
            client.onDisconnect = { [weak self] reason in
                DispatchQueue.main.async {
                    self?.running = false
                    self?.work(in: nil)
                    self?.hud.setMode(.idle)
                    self?.hud.setStatus("Engine stopped", detail: "\(reason)\nLog: \(EngineProcess.logURL.path)")
                }
            }
            engine = client
            await MainActor.run { self.hud.setStatus("Starting the model…", detail: "The first launch loads several GB into memory.") }
            client.connect()
        } catch {
            await MainActor.run { self.hud.setStatus("Could not start", detail: error.localizedDescription) }
        }
    }

    private func setUpMenuBarItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let icon = Bundle.main.image(forResource: "MenuBarIcon") {
            icon.size = NSSize(width: 18, height: 18)
            icon.isTemplate = true  // macOS colours it to suit the menu bar
            icon.accessibilityDescription = "Skyfall"
            item.button?.image = icon
            item.button?.toolTip = "Skyfall"
        } else {
            item.button?.title = "Skyfall"  // run straight from the Swift build, without the app's resources
        }
        let menu = NSMenu()
        menu.addItem(withTitle: "Show Skyfall", action: #selector(focusInput), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Stop Current Task", action: #selector(stopFromMenu), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Start a New Conversation", action: #selector(forgetConversation), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Clear Notes from the Screen", action: #selector(clearNotes), keyEquivalent: "").target = self
        menu.addItem(.separator())
        for (key, title) in [("auto", "Act for Me"), ("confirm", "Ask Before Every Step"), ("guide", "Guide Me (I Do the Clicking)")] {
            let entry = NSMenuItem(title: title, action: #selector(chooseMode(_:)), keyEquivalent: "")
            entry.target = self
            entry.representedObject = key
            entry.state = key == mode ? .on : .off
            modeItems[key] = entry
            menu.addItem(entry)
        }
        menu.addItem(.separator())
        let modelMenu = NSMenu()
        let current = modelChoice ?? ProcessInfo.processInfo.environment["SKYFALL_MODEL"] ?? Self.models[0].id
        for model in Self.models {
            let entry = NSMenuItem(title: model.title, action: #selector(chooseModel(_:)), keyEquivalent: "")
            entry.target = self
            entry.representedObject = model.id
            entry.state = model.id == current ? .on : .off
            modelItems[model.id] = entry
            modelMenu.addItem(entry)
        }
        let modelItem = NSMenuItem(title: "Model", action: nil, keyEquivalent: "")
        modelItem.submenu = modelMenu
        if Self.models.count > 1 { menu.addItem(modelItem) }  // nothing to choose with one model
        let speak = NSMenuItem(title: "Speak Answers Aloud", action: #selector(toggleSpeak), keyEquivalent: "")
        speak.target = self
        speak.state = speakReplies ? .on : .off
        speakItem = speak
        menu.addItem(speak)
        let background = NSMenuItem(title: "Work in the Background (Experimental)", action: #selector(toggleBackground), keyEquivalent: "")
        background.target = self
        background.state = backgroundMode ? .on : .off
        background.toolTip = "Skyfall works inside the app that is in front when you give the task, and stays in it. You can switch to another app and carry on: it does not move your pointer or take the keyboard."
        backgroundItem = background
        menu.addItem(background)
        let byName = NSMenuItem(title: "Press Controls by Name (Experimental)", action: #selector(togglePressByName), keyEquivalent: "")
        byName.target = self
        byName.state = pressByName ? .on : .off
        byName.toolTip = "Gives the model a numbered list of the buttons and fields in the front window, read through accessibility, so it can pick one by number instead of aiming at it. Each step takes a little longer."
        pressByNameItem = byName
        menu.addItem(byName)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Skyfall", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.menu = menu
        statusItem = item
    }

    @objc private func focusInput() { if running { hud.reveal() } else { hud.focusInput() } }
    @objc private func stopFromMenu() { abort() }
    @objc private func clearNotes() { overlay.clearNotes() }

    @objc private func chooseMode(_ sender: NSMenuItem) {
        guard let key = sender.representedObject as? String else { return }
        mode = key
        UserDefaults.standard.set(key, forKey: "mode")
        for (k, entry) in modeItems { entry.state = k == key ? .on : .off }
    }

    /// Switch models: stop the engine, wait for its memory to be released, and start it again with the new one.
    @objc private func chooseModel(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, !switchingModel else { return }
        guard sender.state != .on else { return }
        guard !running else {
            hud.reveal()
            hud.setStatus("Stop the current task first", detail: "Then choose the model again.")
            return
        }
        switchingModel = true
        modelChoice = id
        UserDefaults.standard.set(id, forKey: "model")
        for (key, entry) in modelItems { entry.state = key == id ? .on : .off }
        voiceReady = false
        hud.setListening(handsFree, available: false)
        hud.reveal()
        hud.setActivity(.thinking)
        // The 9B needs about 12 GB to itself. On a 16 GB Mac with other apps open it does not fit, and
        // the whole machine slows to a crawl while it swaps.
        let gigabytes = Double(ProcessInfo.processInfo.physicalMemory) / 1_073_741_824
        let tight = id.contains("9B") && gigabytes < 23
        hud.setStatus("Switching model…", detail: tight
            ? "This Mac has \(Int(gigabytes.rounded())) GB. The 9B model needs about 12 GB to itself, so expect very slow steps or a stall unless most other apps are closed. Switch back to the 4B from the menu if it hangs."
            : "\(sender.title). A model that is not on this Mac yet is downloaded first, which can take a while.")
        let old = engine
        engine = nil
        old?.close()
        Task.detached {
            self.engineProcess.stopAndWait()
            await self.startEngine()
            await MainActor.run { self.switchingModel = false }
        }
    }

    /// The list changes the model's instructions, which are read once at load, so the engine restarts.
    @objc private func togglePressByName() {
        guard !switchingModel else { return }
        guard !running else {
            hud.reveal()
            hud.setStatus("Stop the current task first", detail: "Then choose it again.")
            return
        }
        pressByName.toggle()
        UserDefaults.standard.set(pressByName, forKey: "pressByName")
        pressByNameItem?.state = pressByName ? .on : .off
        switchingModel = true
        voiceReady = false
        hud.setListening(handsFree, available: false)
        hud.reveal()
        hud.setActivity(.thinking)
        hud.setStatus("Restarting…", detail: pressByName ? "Pressing controls by name is on." : "Pressing controls by name is off.")
        let old = engine
        engine = nil
        old?.close()
        Task.detached {
            self.engineProcess.stopAndWait()
            await self.startEngine()
            await MainActor.run { self.switchingModel = false }
        }
    }

    @objc private func toggleBackground() {
        backgroundMode.toggle()
        UserDefaults.standard.set(backgroundMode, forKey: "backgroundMode")
        backgroundItem?.state = backgroundMode ? .on : .off
        if !running {
            hud.setStatus(backgroundMode ? "Background mode is on" : "Background mode is off", detail: backgroundMode
                ? "Give a task while the app to work in is in front. Then switch to anything else: Skyfall stays in that app and leaves your pointer and keyboard alone."
                : idleHint)
        }
    }

    /// Point a background task at an app: what it looks at, and where its input goes.
    private func work(in app: NSRunningApplication?) {
        backgroundApp = app
        actuator.backgroundPid = app?.processIdentifier
        if app == nil { actuator.region = nil }
    }

    /// Marks are drawn on the screen, so they only make sense when the app being worked in is the one in view.
    private var marksAreVisible: Bool {
        guard let app = backgroundApp else { return true }
        return NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier
    }

    @objc private func toggleSpeak() {
        speakReplies.toggle()
        UserDefaults.standard.set(speakReplies, forKey: "speakReplies")
        speakItem?.state = speakReplies ? .on : .off
        if !speakReplies { speaker.stop() }
    }

    /// Skyfall reminds the model of the last few tasks and answers; this clears that.
    @objc private func forgetConversation() {
        engine?.send(["type": "forget"])
        if !running { hud.setStatus("Ready", detail: "Started a new conversation.") }
    }

    /// Esc pressed twice within half a second stops the task, from any app.
    private func installAbortHotkey() {
        let handler: (NSEvent) -> Void = { [weak self] event in
            guard let self, event.keyCode == 53 else { return }
            // Ignore Esc presses that Skyfall itself posted.
            if event.cgEvent?.getIntegerValueField(.eventSourceUserData) == Actuator.eventTag { return }
            self.speaker.stop()  // one Esc is enough to stop it talking
            let now = Date()
            if now.timeIntervalSince(self.lastEscape) < 0.5 { self.abort() }
            self.lastEscape = now
        }
        if let global = NSEvent.addGlobalMonitorForEvents(matching: .keyDown, handler: handler) { monitors.append(global) }
        if let local = NSEvent.addLocalMonitorForEvents(matching: .keyDown, handler: { handler($0); return $0 }) { monitors.append(local) }
    }

    /// Optional (SKYFALL_STOP_ON_INPUT=1): touching the mouse or keyboard during a task stops Skyfall.
    private func installTakeoverMonitor() {
        let mask: NSEvent.EventTypeMask = [.keyDown, .leftMouseDown, .rightMouseDown, .scrollWheel, .mouseMoved]
        let global = NSEvent.addGlobalMonitorForEvents(matching: mask) { [weak self] event in
            guard let self, self.running, !self.aborted, self.pendingApproval == nil else { return }
            // Skip Skyfall's own input: by its tag, and by timing in case the tag is not carried through.
            if event.cgEvent?.getIntegerValueField(.eventSourceUserData) == Actuator.eventTag { return }
            if Date().timeIntervalSince(self.actuator.lastPost) < 0.25 { return }
            if event.type == .keyDown, event.keyCode == 53 { return }  // Esc is handled by the double-press
            if event.type == .mouseMoved {
                // Ignore a bumped desk: require a deliberate movement within a short window.
                let now = Date()
                if now.timeIntervalSince(self.moveWindowStart) > 0.3 { self.moveWindowStart = now; self.moveDistance = 0 }
                self.moveDistance += abs(event.deltaX) + abs(event.deltaY)
                if self.moveDistance < 60 { return }
            }
            self.abort(reason: "You took control")
        }
        if let global { monitors.append(global) }
    }

    // MARK: voice

    /// Hold the right Option key to talk, from any app. Speaking during a task pauses it.
    private func installTalkKey() {
        let handler: (NSEvent) -> Void = { [weak self] event in
            guard let self, event.keyCode == Self.talkKeyCode else { return }
            let down = event.modifierFlags.contains(.option)
            if down, !self.talkKeyDown { self.talkBegan() } else if !down, self.talkKeyDown { self.talkEnded() }
        }
        if let global = NSEvent.addGlobalMonitorForEvents(matching: .flagsChanged, handler: handler) { monitors.append(global) }
        if let local = NSEvent.addLocalMonitorForEvents(matching: .flagsChanged, handler: { handler($0); return $0 }) { monitors.append(local) }
    }

    // Hands-free: the microphone stays open and each thing you say is acted on when you pause.

    private var idleHint: String {
        if handsFree { return "Listening. Just say what you want, or type it. Say “stop” to stop a task." }
        return voiceReady ? "Type a task, or hold the right Option key and speak. Press Esc twice to stop."
                          : "Type a task and press Return. Press Esc twice to stop."
    }

    private func installListener() {
        listener.onSpeechStart = { [weak self] in
            // While Skyfall is talking, the microphone hears Skyfall: do not take that as the user.
            guard let self, self.handsFree, self.pendingApproval == nil, !self.speaker.isSpeaking else { return }
            self.hud.setActivity(.listening)
            self.hearingSpeech = true
            if self.running { self.engine?.send(["type": "listen", "on": true]) }  // pause the task
            self.hud.setStatus("Listening…")
        }
        listener.onPartial = { [weak self] pcm in
            guard let self, self.hearingSpeech, !self.running else { return }
            self.engine?.sendAudio(pcm, partial: true)
        }
        listener.onUtterance = { [weak self] pcm in
            guard let self, self.hearingSpeech else { return }
            self.hearingSpeech = false
            self.hud.setActivity(self.running ? .thinking : .idle)
            self.engine?.sendAudio(pcm)
        }
        listener.onFalseStart = { [weak self] in
            guard let self, self.hearingSpeech else { return }
            self.hearingSpeech = false
            self.hud.setActivity(self.running ? .thinking : .idle)
            self.engine?.send(["type": "listen", "on": false])
            self.hud.setStatus(self.running ? "Working on it" : "Ready", detail: self.running ? "" : self.idleHint)
        }
    }

    private func toggleHandsFree() {
        guard voiceReady else { return }
        if handsFree {
            handsFree = false
            hearingSpeech = false
            listener.stop()
            engine?.send(["type": "listen", "on": false])
            UserDefaults.standard.set(false, forKey: "handsFree")
            hud.setListening(false)
            if !running { hud.setStatus("Ready", detail: idleHint) }
            return
        }
        Mic.requestAccess { [weak self] granted in
            guard let self else { return }
            guard granted else {
                self.hud.setStatus("Skyfall needs the microphone", detail: "Turn it on in System Settings › Privacy & Security › Microphone.")
                return
            }
            do {
                try self.listener.start()
                self.handsFree = true
                UserDefaults.standard.set(true, forKey: "handsFree")
                self.hud.setListening(true)
                if !self.running { self.hud.setStatus("Ready", detail: self.idleHint) }
            } catch {
                self.hud.setStatus("Could not use the microphone", detail: error.localizedDescription)
            }
        }
    }

    private func talkBegan() {
        guard voiceReady, pendingApproval == nil, !handsFree else { return }
        talkKeyDown = true
        talkStarted = Date()
        Mic.requestAccess { [weak self] granted in
            guard let self else { return }
            guard granted else {
                self.talkKeyDown = false
                self.hud.setStatus("Skyfall needs the microphone", detail: "Turn it on in System Settings › Privacy & Security › Microphone.")
                return
            }
            guard self.talkKeyDown else { return }  // let go while the permission prompt was up
            do {
                try self.mic.start()
                if self.running { self.engine?.send(["type": "listen", "on": true]) }  // pause the task
                self.hud.setStatus("Listening…", detail: "Let go of the right Option key when you are done.")
            } catch {
                self.talkKeyDown = false
                self.hud.setStatus("Could not use the microphone", detail: error.localizedDescription)
            }
        }
    }

    private func talkEnded() {
        talkKeyDown = false
        guard mic.isRecording else { return }
        let pcm = mic.stop()
        // A quick tap is not speech: carry on as if nothing happened.
        if Date().timeIntervalSince(talkStarted) < 0.35 || pcm.count < 6_000 {
            engine?.send(["type": "listen", "on": false])
            hud.setStatus(running ? "Working on it" : "Ready", detail: running ? "" : "Hold the right Option key to talk, or type a task.")
            return
        }
        hud.setStatus("Transcribing…")
        engine?.sendAudio(pcm)
    }

    private func heard(_ text: String, handled: String) {
        // With the microphone always open, a stray word or a cough must not start a task.
        if handsFree, handled == "none", text.split(separator: " ").count < 2 {
            hud.setStatus("Ready", detail: idleHint)
            return
        }
        guard !text.isEmpty else {
            hud.setStatus(running ? "Working on it" : "Ready", detail: "I did not catch that.")
            return
        }
        switch handled {
        case "stop":
            aborted = true
            stopReason = "You said stop"
            hud.setStatus("Stopping…", detail: "Heard: \(text)")
        case "guidance":
            hud.setStatus("Working on it", detail: "Heard: \(text)")
        default:
            submit(text)  // nothing was running, so this is a new task
        }
    }

    // MARK: user actions

    private func submit(_ text: String) {
        guard let engine, !running else { return }
        running = true
        aborted = false
        stopReason = nil
        moveDistance = 0
        hud.releaseFocus()  // keystrokes must go to the user's app from here on
        hud.setMode(.running)
        hud.setStatus("Working on it", detail: text)
        hud.setActivity(.thinking)
        steps = []
        speaker.stop()
        overlay.clearNotes()  // notes from the last task stay up until the next one starts
        var message: [String: Any] = ["type": "task", "text": text, "mode": mode]
        let front = NSWorkspace.shared.frontmostApplication
        if let app = front?.localizedName { message["frontmost_app"] = app }
        if backgroundMode, let front, front.processIdentifier != getpid() {
            work(in: front)
            message["background"] = backgroundName
            hud.setStatus("Working in \(backgroundName), in the background", detail: text)
        } else {
            work(in: nil)
        }
        engine.send(message)
    }

    private func abort(reason: String? = nil) {
        guard running, !aborted else { return }
        aborted = true
        stopReason = reason
        engine?.send(["type": "abort"])
        hud.setStatus(reason.map { "\($0). Stopping…" } ?? "Stopping…")
    }

    private func answerApproval(_ granted: Bool) {
        guard let id = pendingApproval else { return }
        pendingApproval = nil
        overlay.clear()
        hud.setApprovalTitles(allow: "Allow", deny: "Don't allow")
        hud.setActivity(.thinking)
        hud.setMode(.running)
        engine?.send(["type": "approval", "id": id, "granted": granted])
    }

    /// Draw a mark at a spot: an outline of the real control when accessibility knows it, else a ring.
    private func showMark(at spot: CGPoint, text: String, hold: Bool, arrow: Bool = true, seconds: Double = 1.1) {
        guard marksAreVisible else { return }
        let pointer: CGPoint? = arrow ? CGEvent(source: nil)?.location : nil
        work.async {
            // The lookup can take a moment, so it stays off the main thread.
            let outline = self.actuator.useAccessibility ? AX.target(at: spot, within: self.actuator.backgroundPid)?.frame : nil
            DispatchQueue.main.async {
                self.overlay.show(at: spot, text: text, hold: hold, outline: outline, arrowFrom: pointer, seconds: seconds)
            }
        }
    }

    // MARK: engine messages

    private func handle(_ m: [String: Any]) {
        guard let type = m["type"] as? String else { return }
        switch type {
        case "ready":
            hud.setMode(.idle)
            voiceReady = m["voice"] as? Bool ?? false
            engineWantsControls = m["elements"] as? Bool ?? false
            hud.setListening(handsFree, available: voiceReady)
            hud.setStatus("Ready", detail: idleHint)
            // Come back the way the user left it.
            if voiceReady, UserDefaults.standard.bool(forKey: "handsFree"), !handsFree { toggleHandsFree() }
        case "observe":
            guard let id = m["id"] as? Int else { return }
            if running, !hearingSpeech { hud.setActivity(.thinking) }
            Task {
                do {
                    if let target = self.backgroundApp {
                        // Background mode: only that app's window, wherever it is and whatever covers it.
                        let name = target.localizedName ?? "the app"
                        let shot = try await Background.settledShot(pid: target.processIdentifier, name: name, targetWidth: self.frameWidth)
                        self.actuator.region = shot.frame
                        let controls = self.engineWantsControls && self.actuator.useAccessibility
                            ? AX.controls(on: shot.frame, pid: target.processIdentifier) : []
                        self.engine?.sendFrame(id: id, jpeg: shot.jpeg, frontmostApp: name, elements: controls)
                        return
                    }
                    let frame = try await self.screen.settledFrame()
                    let app = await MainActor.run { NSWorkspace.shared.frontmostApplication?.localizedName }
                    // Listed straight after the picture is taken, so the two describe the same screen.
                    let controls = self.engineWantsControls && self.actuator.useAccessibility ? AX.controls(on: self.actuator.screenBounds) : []
                    self.engine?.sendFrame(id: id, jpeg: frame.jpeg, frontmostApp: app, elements: controls)
                } catch let problem as Background.Problem {
                    await MainActor.run {
                        self.stopReason = problem.localizedDescription
                        self.aborted = true
                    }
                    self.engine?.send(["type": "abort"])
                } catch {
                    await MainActor.run { self.hud.setStatus("Screen capture failed", detail: error.localizedDescription) }
                    self.engine?.send(["type": "abort"])
                }
            }
        case "settle":
            guard let id = m["id"] as? Int else { return }
            Task {
                if self.backgroundApp != nil {
                    // The window may be covered, so the display's stream says nothing about it. The next picture waits for it to be still.
                    try? await Task.sleep(nanoseconds: 250_000_000)
                } else {
                    _ = try? await self.screen.waitUntilSettled()
                }
                self.engine?.send(["type": "settled", "id": id])
            }
        case "inspect":
            guard let id = m["id"] as? Int, let x = (m["x"] as? NSNumber)?.doubleValue, let y = (m["y"] as? NSNumber)?.doubleValue else { return }
            work.async {
                var reply: [String: Any] = ["type": "element", "id": id]
                if self.actuator.useAccessibility, let target = AX.target(at: self.actuator.screenPoint(x: x, y: y), within: self.actuator.backgroundPid) {
                    reply["role"] = AX.plainRole(target.role, secure: target.secure)
                    reply["label"] = target.label
                }
                self.engine?.send(reply)
            }
        case "action":
            guard let id = m["id"] as? Int, let action = m["action"] as? [String: Any] else { return }
            let description = m["description"] as? String ?? "Acting"
            hud.setStatus(description)
            hud.setActivity(.acting)
            steps.append(description)
            // Show where, since a press through accessibility does not move the pointer.
            let spot: CGPoint? = {
                guard let x = (action["x"] as? NSNumber)?.doubleValue, let y = (action["y"] as? NSNumber)?.doubleValue else { return nil }
                return actuator.screenPoint(x: x, y: y)
            }()
            if (action["kind"] as? String) == "note" {
                // Writing on the screen only draws. The engine has already found clear space for it.
                let extra = action["extra"] as? [String: Any]
                let place = (extra?["box"] as? [NSNumber])?.map(\.doubleValue) ?? []
                let number = (extra?["n"] as? Int) ?? 1
                if !marksAreVisible {
                    engine?.send(["type": "result", "id": id, "ok": false, "message": "Notes cannot be shown while \(backgroundName) is in the background, because the user is looking at another app. Put what you wanted to say in your answer instead."])
                    return
                }
                if let spot, place.count == 4, let text = action["text"] as? String {
                    let origin = actuator.screenPoint(x: place[0], y: place[1])
                    let far = actuator.screenPoint(x: min(place[0] + place[2], 1), y: place[1])
                    overlay.addNote(number: number, text: text, anchor: spot, origin: origin, width: far.x - origin.x)
                    engine?.send(["type": "result", "id": id, "ok": true, "message": "Note \(number) is on the screen for the user."])
                } else {
                    engine?.send(["type": "result", "id": id, "ok": false, "message": "The note could not be shown."])
                }
                return
            }
            if (action["kind"] as? String) == "point" {
                // Pointing only draws: outline the real control, with an arrow from the pointer, and leave it up.
                if !marksAreVisible {
                    engine?.send(["type": "result", "id": id, "ok": false, "message": "Nothing can be pointed at while \(backgroundName) is in the background, because the user is looking at another app. Describe where it is in your answer instead."])
                    return
                }
                if let spot {
                    let label = (action["text"] as? String) ?? (action["element"] as? String) ?? ""
                    showMark(at: spot, text: label, hold: false, seconds: 12)
                }
                engine?.send(["type": "result", "id": id, "ok": true, "message": "Highlighted it on screen for the user."])
                return
            }
            if let spot { showMark(at: spot, text: description, hold: false, arrow: false) }
            work.async {
                var reply: [String: Any] = ["type": "result", "id": id]
                if self.aborted {
                    reply["ok"] = false
                    reply["message"] = "Stopped by the user."
                } else {
                    do {
                        reply["message"] = try self.actuator.perform(action)
                        reply["ok"] = true
                    } catch {
                        reply["ok"] = false
                        reply["message"] = error.localizedDescription
                    }
                }
                self.engine?.send(reply)
            }
        case "approval_request":
            guard let id = m["id"] as? Int else { return }
            pendingApproval = id
            hud.reveal()  // an approval needs the user, even if they closed the panel
            hud.setMode(.approval)
            hud.setActivity(.waiting)
            let description = m["description"] as? String ?? ""
            let reason = m["reason"] as? String ?? ""
            let target = m["action"] as? [String: Any]
            if let x = (target?["x"] as? NSNumber)?.doubleValue, let y = (target?["y"] as? NSNumber)?.doubleValue {
                // In guide mode the arrow leads the user's pointer to the spot.
                showMark(at: actuator.screenPoint(x: x, y: y), text: description, hold: true, arrow: reason == "guide")
            }
            if reason == "guide" {
                // Guide mode: Skyfall points, the user acts.
                steps.append(description)
                hud.setApprovalTitles(allow: "I did it", deny: "Skip")
                hud.setStatus("Your turn: \(description)", detail: "Do this step yourself, then click “I did it”. Skyfall will not click or type.")
            } else {
                hud.setApprovalTitles(allow: "Allow", deny: "Don't allow")
                hud.setStatus("Allow this? \(description)", detail: "Asking because \(reason.hasPrefix("you ") ? reason : "the \(reason.isEmpty ? "action may be hard to undo" : reason)").")
                NSSound.beep()
            }
        case "status":
            if (m["phase"] as? String) == "loading" { hud.setStatus("Loading the model…", detail: m["text"] as? String ?? "") }
        case "done":
            running = false
            pendingApproval = nil
            work(in: nil)
            hud.setMode(.idle)
            let outcome = m["outcome"] as? String ?? ""
            let stepCount = m["steps"] as? Int ?? 0
            var detail = "\(stepCount) step\(stepCount == 1 ? "" : "s")"
            if let lat = m["step_latency"] as? [String: Any], let p50 = lat["p50"] as? Double {
                detail += String(format: ", %.1f s per step (median)", p50)
            }
            let answer = m["answer"] as? String ?? ""
            overlay.clear()
            hud.setApprovalTitles(allow: "Allow", deny: "Don't allow")
            hud.setActivity(outcome == "error" ? .problem : .idle)
            if (m["instant"] as? Bool) == true {
                // A simple command that ran without the model: nothing to report beyond what it did.
                hud.setStatus(outcome == "done" ? "Done" : "Stopped", detail: steps.joined(separator: ", "))
                steps = []
                return
            }
            // Keep a record of what was done alongside the answer.
            let record = steps.isEmpty ? "" : "**Steps**\n" + steps.enumerated().map { "\($0.offset + 1). \($0.element)" }.joined(separator: "\n")
            steps = []
            if speakReplies, outcome == "done", !answer.isEmpty { speaker.speak(answer) }
            switch outcome {
            case "done":
                if answer.isEmpty, record.isEmpty { hud.setStatus("Done", detail: detail) } else {
                    hud.reveal()
                    hud.showAnswer([answer, record].filter { !$0.isEmpty }.joined(separator: "\n\n"), title: "Done", detail: detail)
                }
            case "aborted": hud.setStatus(stopReason.map { "Stopped: \($0.prefix(1).lowercased() + $0.dropFirst())" } ?? "Stopped", detail: detail)
            default:
                if answer.isEmpty, record.isEmpty { hud.setStatus("Could not finish", detail: detail) } else {
                    hud.showAnswer([answer, record].filter { !$0.isEmpty }.joined(separator: "\n\n"), title: "Could not finish", detail: detail)
                }
            }
        case "heard":
            if (m["partial"] as? Bool) == true {
                if hearingSpeech, !running { hud.setStatus("Listening…", detail: m["text"] as? String ?? "") }
            } else {
                heard(m["text"] as? String ?? "", handled: m["handled"] as? String ?? "none")
            }
        case "error":
            hud.setActivity(.problem)
            hud.setStatus("Something went wrong", detail: m["message"] as? String ?? "")
        default:
            break
        }
    }
}
