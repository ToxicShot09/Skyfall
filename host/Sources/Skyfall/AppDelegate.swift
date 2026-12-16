import AppKit
import ApplicationServices
import Carbon.HIToolbox
import CoreGraphics

/// Wires the pieces together: HUD <-> engine <-> screen capture and input.
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuItemValidation {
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
    private let glow = Glow()
    private var edgeLight = UserDefaults.standard.object(forKey: "edgeLight") as? Bool ?? true
    private var edgeLightItem: NSMenuItem?
    private var shortcut: Hotkey?
    /// Sends what has been said so far while the talk key is held, for a live transcript.
    private var partialTimer: Timer?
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
    /// The model is loaded and the engine takes tasks.
    private var ready = false
    /// The user pressed pause. The engine waits, and the panel has the keyboard.
    private var paused = false
    /// What "Try again" does.
    private var retry: () -> Void = {}
    private var problem = ""  // the engine's latest error, until it is shown with what it ended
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
        let panel = hud.model
        panel.mode = mode
        panel.onSubmit = { [weak self] in self?.submit($0) }
        panel.onPause = { [weak self] in self?.pause() }
        panel.onResume = { [weak self] in self?.resume() }
        panel.onStop = { [weak self] in self?.abort() }
        panel.onAnswer = { [weak self] in self?.answerApproval($0) }
        panel.onHandsFree = { [weak self] in self?.toggleHandsFree() }
        panel.onMode = { [weak self] in self?.setMode($0) }
        panel.onMenu = { [weak self] in self?.statusItem?.menu?.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil) }
        panel.onDismiss = { [weak self] in self?.hud.showReady() }
        panel.onRetry = { [weak self] in self?.retry() }
        panel.onOpenLog = { NSWorkspace.shared.open(EngineProcess.logURL) }
        panel.onAllow = { [weak self] in self?.ask(for: $0) }
        panel.onRelaunch = { [weak self] in self?.relaunch() }
        Mic.onLevel = { [weak panel] rms, seconds in DispatchQueue.main.async { if panel?.phase == .listening { panel?.meter.hear(rms: rms, seconds: seconds) } } }
        shortcut = Hotkey(keyCode: kVK_Space, modifiers: shiftKey | optionKey) { [weak self] in self?.shortcutPressed() }
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main) { [weak self] _ in self?.showWhereItWorks() }
        showWhereItWorks()
        installListener()
        hud.show()
        actuator.isAborted = { [weak self] in self?.aborted ?? false }
        // A background task that opens another app carries on inside that one.
        actuator.onRetarget = { [weak self] app in
            guard let self, self.backgroundApp != nil else { return }
            self.work(in: app)
            DispatchQueue.main.async { self.showWhereItWorks() }
        }

        guard permissions().allSatisfy(\.granted) else {
            hud.showSetup(permissions())
            waitForPermissions()
            return
        }
        permissionsGranted()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        focusInput()
        return false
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

    private func permissions() -> [PanelModel.Permission] {
        [
            .init(id: "Privacy_ScreenCapture", name: "Screen Recording", why: "To see what is on your screen", symbol: "rectangle.dashed.badge.record", granted: CGPreflightScreenCaptureAccess()),
            .init(id: "Privacy_Accessibility", name: "Accessibility", why: "To click and type for you", symbol: "accessibility", granted: AXIsProcessTrusted()),
        ]
    }

    /// Ask macOS for one permission, and open the page where the switch is.
    private func ask(for permission: PanelModel.Permission) {
        if permission.id == "Privacy_ScreenCapture" {
            CGRequestScreenCaptureAccess()  // this is also what puts Skyfall in the list
        } else {
            _ = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
        }
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(permission.id)") { NSWorkspace.shared.open(url) }
    }

    /// Tick each switch as it is turned on, then carry on, without a relaunch where macOS allows it.
    private func waitForPermissions() {
        permissionTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            guard let self else { return timer.invalidate() }
            let now = self.permissions()
            self.hud.showSetup(now)
            guard now.allSatisfy(\.granted) else { return }
            timer.invalidate()
            self.permissionTimer = nil
            // Long enough to see the last tick.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { self.permissionsGranted() }
        }
    }

    /// Quit and open again: macOS sometimes only lets an app see the screen from its next launch.
    private func relaunch() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "while kill -0 \"$1\" 2>/dev/null; do sleep 0.2; done; open \"$2\"", "sh", String(getpid()), Bundle.main.bundlePath]
        try? p.run()
        NSApp.terminate(nil)
    }

    private func start() async {
        await MainActor.run { hud.showStarting("Getting ready") }
        do {
            try await screen.start(targetWidth: frameWidth)
        } catch {
            await MainActor.run {
                retry = { [weak self] in Task { await self?.start() } }
                hud.showFailure("Could not see the screen", error.localizedDescription, canRetry: true)
            }
            return
        }
        await startEngine()
    }

    private func startEngine() async {
        await MainActor.run {
            ready = false
            retry = { [weak self] in self?.restartEngine() }
        }
        do {
            let endpoint = try engineProcess.start(model: modelChoice, elements: pressByName)
            let client = EngineClient(url: endpoint.url, token: endpoint.token)
            client.onMessage = { [weak self] message in DispatchQueue.main.async { self?.handle(message) } }
            client.onDisconnect = { [weak self] reason in DispatchQueue.main.async { self?.engineStopped(reason) } }
            engine = client
            await MainActor.run { self.hud.showStarting("Getting ready", Self.loading) }
            client.connect()
        } catch {
            await MainActor.run { self.hud.showFailure("Could not start", error.localizedDescription, canRetry: true) }
        }
    }

    private static let loading = "Loading the model into memory. The first launch takes the longest, because the model is downloaded first."

    private func engineStopped(_ reason: String) {
        running = false
        ready = false
        paused = false
        pendingApproval = nil
        aborted = true  // whatever is being typed or dragged right now
        work(in: nil)
        overlay.clear()
        glow.set(.off)
        hud.showFailure("The engine stopped", problem.isEmpty ? reason : problem, canRetry: true)
        problem = ""
    }

    /// Stop the engine, wait for its memory to be released, and start it again with the settings as they are now.
    private func restartEngine(_ title: String = "Getting ready", _ detail: String = AppDelegate.loading) {
        guard !switchingModel else { return }
        switchingModel = true
        ready = false
        voiceReady = false
        hud.model.voiceReady = false
        hud.reveal()
        hud.showStarting(title, detail)
        let old = engine
        engine = nil
        old?.close()
        Task.detached {
            self.engineProcess.stopAndWait()
            await self.startEngine()
            await MainActor.run { self.switchingModel = false }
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
        let show = NSMenuItem(title: "Show Skyfall", action: #selector(focusInput), keyEquivalent: " ")
        show.keyEquivalentModifierMask = [.option, .shift]
        show.target = self
        menu.addItem(show)
        menu.addItem(withTitle: "Stop Current Task", action: #selector(stopFromMenu), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Start a New Conversation", action: #selector(forgetConversation), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Clear Notes from the Screen", action: #selector(clearNotes), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Clear Recent Tasks", action: #selector(clearRecents), keyEquivalent: "").target = self
        menu.addItem(.separator())
        for (key, title) in [("auto", "Act for Me"), ("confirm", "Ask Before Each Step"), ("guide", "Guide Me")] {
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
        let light = NSMenuItem(title: "Light the Screen’s Edge While Working", action: #selector(toggleEdgeLight), keyEquivalent: "")
        light.target = self
        light.state = edgeLight ? .on : .off
        edgeLightItem = light
        menu.addItem(light)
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

    @objc private func focusInput() {
        if running, !paused { hud.reveal() } else { hud.focusInput() }
    }
    @objc private func stopFromMenu() { abort() }
    @objc private func clearNotes() { overlay.clearNotes() }
    @objc private func clearRecents() { hud.model.forgetRecents() }

    /// The shortcut works as a switch: once to open the panel, again to put it away.
    private func shortcutPressed() {
        if running, !paused {
            hud.isShown ? hud.model.onTuck(true) : hud.reveal()
        } else if hud.hasKeyboard {
            hud.releaseFocus()
        } else {
            hud.focusInput()
        }
    }

    /// What cannot be done right now is greyed out, instead of being refused afterwards.
    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        switch item.action {
        case #selector(stopFromMenu): return running && !aborted
        case #selector(chooseModel(_:)), #selector(togglePressByName): return !running && !switchingModel
        case #selector(forgetConversation): return ready && !running
        case #selector(clearNotes): return overlay.hasNotes
        case #selector(clearRecents): return !hud.model.recents.isEmpty
        default: return true
        }
    }

    @objc private func toggleEdgeLight() {
        edgeLight.toggle()
        UserDefaults.standard.set(edgeLight, forKey: "edgeLight")
        edgeLightItem?.state = edgeLight ? .on : .off
        light(running ? (pendingApproval == nil ? .working : .waiting) : .off)
    }

    /// Light the edge of the screen. Not for a background task: the screen is the user's then.
    private func light(_ state: Glow.State) { glow.set(edgeLight && backgroundApp == nil ? state : .off) }

    @objc private func chooseMode(_ sender: NSMenuItem) {
        if let key = sender.representedObject as? String { setMode(key) }
    }

    private func setMode(_ key: String) {
        mode = key
        hud.model.mode = key
        UserDefaults.standard.set(key, forKey: "mode")
        for (k, entry) in modeItems { entry.state = k == key ? .on : .off }
    }

    /// In background mode, say which app a task would work in: the one in front.
    private func showWhereItWorks() {
        let app = backgroundApp ?? (backgroundMode ? NSWorkspace.shared.frontmostApplication : nil)
        guard let app, app.processIdentifier != getpid(), let name = app.localizedName, let icon = app.icon else {
            hud.model.background = nil
            return
        }
        hud.model.background = .init(name: name, icon: icon)
    }

    /// Switch models: stop the engine, wait for its memory to be released, and start it again with the new one.
    @objc private func chooseModel(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, !switchingModel, !running, sender.state != .on else { return }
        modelChoice = id
        UserDefaults.standard.set(id, forKey: "model")
        for (key, entry) in modelItems { entry.state = key == id ? .on : .off }
        // The 9B needs about 12 GB to itself. On a 16 GB Mac with other apps open it does not fit, and
        // the whole machine slows to a crawl while it swaps.
        let gigabytes = Double(ProcessInfo.processInfo.physicalMemory) / 1_073_741_824
        let tight = id.contains("9B") && gigabytes < 23
        restartEngine("Switching model", tight
            ? "This Mac has \(Int(gigabytes.rounded())) GB. The 9B model needs about 12 GB to itself, so expect very slow steps or a stall unless most other apps are closed. Switch back to the 4B from the menu if it hangs."
            : "\(sender.title). A model that is not on this Mac yet is downloaded first, which can take a while.")
    }

    /// The list changes the model's instructions, which are read once at load, so the engine restarts.
    @objc private func togglePressByName() {
        guard !switchingModel, !running else { return }
        pressByName.toggle()
        UserDefaults.standard.set(pressByName, forKey: "pressByName")
        pressByNameItem?.state = pressByName ? .on : .off
        restartEngine("Restarting", pressByName ? "Pressing controls by name is on." : "Pressing controls by name is off.")
    }

    @objc private func toggleBackground() {
        backgroundMode.toggle()
        UserDefaults.standard.set(backgroundMode, forKey: "backgroundMode")
        backgroundItem?.state = backgroundMode ? .on : .off
        showWhereItWorks()
        if !running {
            hud.note(backgroundMode
                ? "Background mode is on. Give a task while the app to work in is in front, then switch to anything else."
                : "Background mode is off.")
        }
    }

    /// Point a background task at an app: what it looks at, and where its input goes.
    private func work(in app: NSRunningApplication?) {
        backgroundApp = app
        actuator.backgroundPid = app?.processIdentifier
        if app == nil { actuator.region = nil }
        showWhereItWorks()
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
        if !running { hud.showReady("Started a new conversation.") }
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

    private func installListener() {
        listener.onSpeechStart = { [weak self] in
            // While Skyfall is talking, the microphone hears Skyfall: do not take that as the user.
            guard let self, self.handsFree, self.pendingApproval == nil, !self.speaker.isSpeaking else { return }
            self.hearingSpeech = true
            if self.running { self.engine?.send(["type": "listen", "on": true]) }  // pause the task
            self.hud.beginListening()
        }
        listener.onPartial = { [weak self] pcm in
            guard let self, self.hearingSpeech, !self.running else { return }
            self.engine?.sendAudio(pcm, partial: true)
        }
        listener.onUtterance = { [weak self] pcm in
            guard let self, self.hearingSpeech else { return }
            self.hearingSpeech = false
            self.hud.beginTranscribing()
            self.engine?.sendAudio(pcm)
        }
        listener.onFalseStart = { [weak self] in
            guard let self, self.hearingSpeech else { return }
            self.hearingSpeech = false
            self.engine?.send(["type": "listen", "on": false])
            self.hud.endListening()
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
            hud.model.handsFree = false
            hud.endListening()
            return
        }
        Mic.requestAccess { [weak self] granted in
            guard let self else { return }
            guard granted else {
                self.hud.note(Self.needsMicrophone)
                return
            }
            do {
                try self.listener.start()
                self.handsFree = true
                UserDefaults.standard.set(true, forKey: "handsFree")
                self.hud.model.handsFree = true
            } catch {
                self.hud.note("Could not use the microphone. \(error.localizedDescription)")
            }
        }
    }

    private static let needsMicrophone = "Skyfall needs the microphone. Turn it on in System Settings › Privacy & Security › Microphone."

    private func talkBegan() {
        guard voiceReady, pendingApproval == nil, !handsFree, !aborted || !running else { return }
        talkKeyDown = true
        talkStarted = Date()
        Mic.requestAccess { [weak self] granted in
            guard let self else { return }
            guard granted else {
                self.talkKeyDown = false
                self.hud.note(Self.needsMicrophone)
                return
            }
            guard self.talkKeyDown else { return }  // let go while the permission prompt was up
            do {
                try self.mic.start()
                if self.running { self.engine?.send(["type": "listen", "on": true]) }  // pause the task
                self.speaker.stop()
                if self.hud.model.tucked { self.hud.reveal() }
                self.hud.beginListening()
                guard !self.running else { return }  // the engine only follows along when nothing is running
                self.partialTimer = Timer.scheduledTimer(withTimeInterval: 0.9, repeats: true) { [weak self] _ in
                    guard let self, self.mic.isRecording else { return }
                    let pcm = self.mic.soFar
                    if pcm.count > 16_000 { self.engine?.sendAudio(pcm, partial: true) }  // half a second
                }
            } catch {
                self.talkKeyDown = false
                self.hud.note("Could not use the microphone. \(error.localizedDescription)")
            }
        }
    }

    private func talkEnded() {
        talkKeyDown = false
        partialTimer?.invalidate()
        partialTimer = nil
        guard mic.isRecording else { return }
        let pcm = mic.stop()
        // A quick tap is not speech: carry on as if nothing happened.
        if Date().timeIntervalSince(talkStarted) < 0.35 || pcm.count < 6_000 {
            engine?.send(["type": "listen", "on": false])
            hud.endListening()
            return
        }
        hud.beginTranscribing()
        engine?.sendAudio(pcm)
    }

    private func heard(_ text: String, handled: String) {
        // With the microphone always open, a stray word or a cough must not start a task.
        if handsFree, handled == "none", text.split(separator: " ").count < 2 {
            hud.endListening()
            return
        }
        guard !text.isEmpty else {
            hud.endListening()
            hud.note("I did not catch that.")
            return
        }
        switch handled {
        case "stop":
            aborted = true
            paused = false
            stopReason = "You said stop"
            hud.showStopping()
        case "guidance":
            if paused { paused = false; hud.releaseFocus() }
            hud.addStep(text, kind: "said")
            hud.showWorking()
            hud.showThinking()
        default:
            hud.endListening()
            submit(text)  // nothing was running, so this is a new task
        }
    }

    // MARK: user actions

    private func submit(_ text: String) {
        if running {
            if paused { resume(saying: text) }
            return
        }
        guard let engine, ready else {
            hud.model.queued = text  // it starts by itself once the model is loaded
            return
        }
        running = true
        aborted = false
        stopReason = nil
        problem = ""
        moveDistance = 0
        hud.releaseFocus()  // keystrokes must go to the user's app from here on
        hud.beginTask(text)
        speaker.stop()
        overlay.clearNotes()  // notes from the last task stay up until the next one starts
        var message: [String: Any] = ["type": "task", "text": text, "mode": mode]
        let front = NSWorkspace.shared.frontmostApplication
        if let app = front?.localizedName { message["frontmost_app"] = app }
        if backgroundMode, let front, front.processIdentifier != getpid() {
            work(in: front)
            message["background"] = backgroundName
        } else {
            work(in: nil)
        }
        light(.working)
        engine.send(message)
    }

    /// Hold the task, and give the user the field to say what to do differently.
    private func pause() {
        guard running, !aborted, !paused, pendingApproval == nil else { return }
        paused = true
        engine?.send(["type": "pause", "on": true])
        hud.showPaused()
        light(.off)
        // Not before whatever is being typed right now is finished, or the rest would land in the field.
        work.async { DispatchQueue.main.async { if self.paused { self.hud.focusInput() } } }
    }

    private func resume(saying text: String? = nil) {
        guard running, paused else { return }
        paused = false
        hud.releaseFocus()
        hud.showWorking()
        hud.showThinking()
        light(.working)
        if let text {
            hud.addStep(text, kind: "said")
            hud.showThinking()
            engine?.send(["type": "say", "text": text])
        }
        engine?.send(["type": "pause", "on": false])
    }

    private func abort(reason: String? = nil) {
        guard running, !aborted else { return }
        aborted = true
        if paused { paused = false; hud.releaseFocus() }
        stopReason = reason
        engine?.send(["type": "abort"])
        hud.showStopping()
    }

    private func answerApproval(_ granted: Bool) {
        guard let id = pendingApproval else { return }
        pendingApproval = nil
        overlay.clear()
        hud.showWorking()
        hud.showThinking()
        light(.working)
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
        if pendingApproval != nil, type == "observe" || type == "action" {
            // The engine stopped waiting for an answer and took it as a no.
            pendingApproval = nil
            overlay.clear()
            hud.showWorking()
            light(.working)
        }
        switch type {
        case "ready":
            ready = true
            voiceReady = m["voice"] as? Bool ?? false
            engineWantsControls = m["elements"] as? Bool ?? false
            hud.model.voiceReady = voiceReady
            hud.model.handsFree = handsFree
            let waiting = hud.model.queued
            hud.model.queued = ""
            hud.showReady()
            // Come back the way the user left it.
            if voiceReady, UserDefaults.standard.bool(forKey: "handsFree"), !handsFree { toggleHandsFree() }
            if !waiting.isEmpty { submit(waiting) }
        case "observe":
            guard let id = m["id"] as? Int else { return }
            if running, !hearingSpeech { hud.showThinking() }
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
                    await MainActor.run {
                        self.stopReason = "Skyfall could not see the screen (\(error.localizedDescription))"
                        self.aborted = true
                    }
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
            if paused {
                // Chosen just before the user pressed pause.
                engine?.send(["type": "result", "id": id, "ok": false, "message": "Not run: the user paused first. Look at the screen again."])
                return
            }
            hud.addStep(description, kind: action["kind"] as? String ?? "")
            glow.pulse()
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
                    // A click meant for something under the panel goes through it.
                    let inTheWay = self.backgroundApp == nil && spot.map { p in DispatchQueue.main.sync { self.hud.covers(p) } } ?? false
                    if inTheWay {
                        DispatchQueue.main.sync { self.hud.stepAside(true) }
                        usleep(80_000)
                    }
                    do {
                        reply["message"] = try self.actuator.perform(action)
                        reply["ok"] = true
                    } catch {
                        reply["ok"] = false
                        reply["message"] = error.localizedDescription
                    }
                    if inTheWay { DispatchQueue.main.async { self.hud.stepAside(false) } }
                }
                self.engine?.send(reply)
            }
        case "approval_request":
            guard let id = m["id"] as? Int else { return }
            if paused {  // asked just before the user pressed pause: the question itself holds the task now
                paused = false
                hud.releaseFocus()
                engine?.send(["type": "pause", "on": false])
            }
            pendingApproval = id
            light(.waiting)
            let description = m["description"] as? String ?? ""
            let reason = m["reason"] as? String ?? ""
            let target = m["action"] as? [String: Any]
            if let x = (target?["x"] as? NSNumber)?.doubleValue, let y = (target?["y"] as? NSNumber)?.doubleValue {
                // In guide mode the arrow leads the user's pointer to the spot.
                showMark(at: actuator.screenPoint(x: x, y: y), text: description, hold: true, arrow: reason == "guide")
            }
            if reason == "guide" {
                // Guide mode: Skyfall points, the user acts.
                hud.addStep(description, kind: target?["kind"] as? String ?? "")
                hud.ask(description, reason: "Do this step yourself. Skyfall will not click or type.", guide: true)
            } else {
                hud.ask(description, reason: "Asking because \(reason.hasPrefix("you ") ? reason : "the \(reason.isEmpty ? "action may be hard to undo" : reason)").", guide: false)
                NSSound.beep()
            }
        case "status":
            if (m["phase"] as? String) == "loading" { hud.showStarting("Getting ready", Self.loading) }
        case "done":
            running = false
            paused = false
            pendingApproval = nil
            work(in: nil)
            overlay.clear()
            light(.off)
            let outcome = m["outcome"] as? String ?? "", answer = m["answer"] as? String ?? ""
            let count = m["steps"] as? Int ?? 0
            let seconds = Int(Date().timeIntervalSince(hud.model.startedAt))
            let took = seconds < 60 ? "\(seconds) s" : "\(seconds / 60) min \(seconds % 60) s"
            let summary = count == 0 ? "" : "\(count) step\(count == 1 ? "" : "s")  ·  \(took)"
            var speed = ""
            if let lat = m["step_latency"] as? [String: Any], let p50 = lat["p50"] as? Double {
                speed = String(format: "%.1f s per step (median)", p50)
            }
            if outcome == "aborted" {
                hud.finish(title: "Stopped", answer: "", detail: stopReason.map { "\($0)." } ?? "", summary: summary, speed: speed, stopped: true)
                return
            }
            if (m["instant"] as? Bool) == true {
                // A simple command that ran without the model: nothing to report beyond what it did.
                hud.finish(title: "Done", answer: "", detail: hud.model.steps.map(\.text).joined(separator: ", "), summary: "")
                return
            }
            if outcome == "error" {
                let text = hud.model.task
                retry = { [weak self] in self?.submit(text) }
                hud.showFailure("Something went wrong", [answer, problem].first { !$0.isEmpty } ?? "The task ended early.", canRetry: true)
                problem = ""
                return
            }
            if speakReplies, outcome == "done", !answer.isEmpty { speaker.speak(answer) }
            hud.finish(title: outcome == "done" ? "Done" : "Could not finish", answer: answer, summary: summary, speed: speed, stopped: outcome != "done")
            hud.reveal()
        case "heard":
            if (m["partial"] as? Bool) == true {
                if !running { hud.hearing(m["text"] as? String ?? "") }
            } else {
                heard(m["text"] as? String ?? "", handled: m["handled"] as? String ?? "none")
            }
        case "error":
            problem = m["message"] as? String ?? ""
            if hud.model.phase == .transcribing { hud.endListening(); hud.note(problem) }
            // During a task, the engine's "done" follows and shows this.
            else if !running {
                retry = { [weak self] in self?.restartEngine() }
                hud.showFailure("Something went wrong", problem, canRetry: true)
            }
        default:
            break
        }
    }
}
