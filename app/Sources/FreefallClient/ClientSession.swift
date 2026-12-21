import AppKit
import Foundation
import FreefallCore

public struct SessionConfig {
    public var brainURL = URL(string: Freefall.defaultBrainURL)!
    /// Background (acting, pointer untouched) by default; Dry-run on request.
    public var mode: InputMode = .background
    public var driveConsent = false
    /// The owner token of the brain the app started (BrainProcess), proved
    /// (never sent) in session.create so that brain honors the user's Drive
    /// consent, confirmations and Live provider, and required back from it
    /// before anything else leaves the app. nil for any other brain: there
    /// the brain's own settings decide and this client can only be stricter.
    public var ownerToken: String?
    public var targetApp: String?
    /// `screen` (default): stream the whole display. `app`: Private mode.
    public var captureMode: CaptureMode = .defaultMode
    /// Legacy confirmation preference for simulated runs.
    public var confirmations = true
    /// How long the confirmation pill waits before answering no. The brain's
    /// countdown is a backstop (it keeps the request open longer); Settings
    /// picks this shorter one (`defaultConfirmCountdown` for a new install).
    public var confirmCountdown: Double = SessionConfig.defaultConfirmCountdown
    /// Long enough to answer by voice or key without a hand on the mouse.
    public static let defaultConfirmCountdown: Double = 30
    /// Voice approvals: each approval the pill shows is also said out loud
    /// with the on-device voice ("Freefall needs your OK: <the line>. Say yes
    /// or no."), and only then can a spoken yes approve it (the brain checks
    /// that the speech began after `confirm.announced`). Off by default; the
    /// app turns it on (tests and freefall-client speak nothing).
    public var voiceApprovals = false
    public var capture = CaptureOptions()
    /// Private mode with a target app: frames, element tables, AX answers and
    /// the reported frontmost app stay limited to that app.
    public var isPrivate: Bool { captureMode.guardsFrames(targetApp: targetApp) }
    public var captureEnabled = true
    public var staleMs: Double = 1500
    /// The companion flies to each pointer or element action. It flies
    /// alongside the action: the action never waits for it to land.
    public var flyToTargets = true
    /// Stop a running command when the user touches the mouse or keyboard.
    /// nil = by mode: on for drive and dry-run, off for background (the user
    /// keeps working while Freefall acts inside another app; Esc twice still
    /// stops everything).
    public var interruptOnUserInput: Bool? = nil
    /// Guide never acts, so the user's own clicks (following the pointer)
    /// never stop it.
    public var interruptsOnInput: Bool { interruptOnUserInput ?? (mode != .background && mode != .guide) }
    /// How much pointer motion counts as a takeover (Settings > Safety).
    /// Applies in Drive and Dry-run; Background keeps Standard.
    public var pointerTolerance: PointerTolerance = .standard
    public var takeoverTolerance: PointerTolerance { pointerTolerance.effective(for: mode) }
    /// Live mode: play the agent's voice (brain -> client PCM). Off for freefall-client.
    public var speakLive = false
    /// This client streams the microphone (the app). The command-line client
    /// streams none, so its overlay never shows Listening: Live sees the
    /// screen there but hears nothing (public #1182).
    public var sendsMicrophone = true
    /// Spoken `say` lines (Settings > Voice). nil = silent (freefall-client default).
    public var speech: SpeechSettings?
    /// The OpenAI key for the optional cloud voice, read only when it is picked.
    public var speechKey: () -> String? = { nil }
    /// Push to talk's last speech path (OnDeviceSpeech.swift): nil = none
    /// (freefall-client). The app passes Apple's on-device recognizer.
    public var onDeviceSpeech: OnDeviceRecognizer?
    /// The language Apple's on-device speech listens for.
    public var speechLocale: Locale = .current
    /// Install the listen-only takeover tap. Drive always installs it; only
    /// the app's `--self-test` (a dry run) turns it off, so the test never
    /// asks for Input Monitoring.
    public var inputTap = true
    /// With capture off: send a plain gray frame twice a second instead of
    /// the screen. Only the app's `--self-test` uses it, with the scripted
    /// Demo model (which never looks at the frame), so the test proves the
    /// brain and the session without recording anything.
    public var blankFrames = false
    /// The model sees its own drawings in the frames (Settings > Drawings,
    /// on by default). Full-screen capture only: Private mode frames never
    /// hold the drawing layer.
    public var drawingsVisible = true
    public init() {}
}

/// Where Guide showed something, in global points (for logs and tests).
public struct GuideMark: Equatable, Sendable {
    public var kind: String  // point | clear | a draw shape (box, circle, arrow, step, answer...)
    public var point: CGPoint?
    public var rect: CGRect?
    public var label: String?
    public init(kind: String, point: CGPoint? = nil, rect: CGRect? = nil, label: String? = nil) {
        self.kind = kind
        self.point = point
        self.rect = rect
        self.label = label
    }
}

/// What the UI (or freefall-client) hears about. All callbacks run on the main queue.
public struct SessionEvents {
    public var log: (String) -> Void = { _ in }
    public var connected: (SessionCreated) -> Void = { _ in }
    public var disconnected: (String) -> Void = { _ in }
    /// The app also owns the microphone and can cancel a pending connection request.
    public var confirmDecision: (String, String) -> Void = { _, _ in }
    public var stopRequested: (() -> Void)?
    public var label: (LabelUpdated) -> Void = { _ in }
    public var task: (TaskUpdated) -> Void = { _ in }
    public var clock: (ClockReport) -> Void = { _ in }
    public var say: (String) -> Void = { _ in }
    public var error: (ErrorEvent) -> Void = { _ in }
    public var commandDone: (WireCommand, ExecOutcome) -> Void = { _, _ in }
    public var safety: (SafetyEvent, Bool) -> Void = { _, _ in }  // (event, finished)
    public var frame: (CapturedFrame) -> Void = { _ in }
    public var liveState: (LiveState) -> Void = { _ in }
    public var liveDiagnostic: (LiveDiagnostic) -> Void = { _ in }
    public var liveTranscript: (LiveTranscript) -> Void = { _ in }
    public var liveActivity: (LiveActivity) -> Void = { _ in }
    /// The brain's answer to handsfree.set (or hands-free ended by Live).
    public var handsFreeState: (HandsFreeState) -> Void = { _ in }
    public var axQuery: (AXQuery, Int, Double) -> Void = { _, _, _ in }  // (query, elements, ms)
    /// A point or ink line was shown on the overlay.
    public var guide: (GuideMark) -> Void = { _ in }
    /// Opt-in diagnostics (Settings > Voice > Log voice diagnostics): one
    /// stage name and redacted fields, written by the app's VoiceTrace with a
    /// monotonic timestamp. Never carries typed text, audio or screen content.
    public var trace: (String, [String: String]) -> Void = { _, _ in }
    public init() {}
}

/// The client half of PROTOCOL.md: streams frames up, runs commands down,
/// acknowledges every line, NACKs on user input, releases held input on stop.
public final class ClientSession {
    public let config: SessionConfig
    /// Pill timeout, copied from `config` so Settings can change it on the
    /// session that is already open.
    public var confirmCountdown: Double
    /// Live voice playback, copied from `config` so turning spoken replies off
    /// in Settings silences the session that is already open.
    public var speakLive: Bool { didSet { if oldValue, !speakLive { voice.flush(reason: "spoken_replies_off") } } }
    public var events = SessionEvents()
    public let clock = SessionClock()
    public let executor: Executor
    public let connection: BrainConnection
    public let overlay: OverlayController?
    public private(set) var sessionID: String?
    public private(set) var busy = false
    public private(set) var stopped = false
    /// `close()` ran. Unlike `stopped`, which the user's Stop and Escape set
    /// too, it never clears.
    private(set) var closed = false
    private var planning = false
    private var takeoverPending = false
    var acceptsTakeover: Bool {
        config.interruptsOnInput && !takeoverPending && !stopped &&
            (planning || busy || !executor.held.isEmpty)
    }
    var capturer: ScreenCapturer?
    var tap: UserInputTap?
    var history: FrameHistory
    var frames: [UInt32: Mapping] = [:]
    var latest: Mapping?
    /// Runs dry-run commands. Internal so tests can read what it recorded.
    let simulation = Executor(mode: .dryRun)
    /// Changes on every stop. A command checks it on the executor queue right
    /// before it runs, and `halt` changes it before it waits on that queue,
    /// so a command still queued when the user stops never posts input.
    private var generation: UUID {
        get { generationLock.withLock { _generation } }
        set { generationLock.withLock { _generation = newValue } }
    }
    private var _generation = UUID()
    private let generationLock = NSLock()
    /// Monotonic time each command arrived, for queue delay (diagnostics only).
    var receivedAt: [String: Double] = [:]
    var startedAt: [String: Double] = [:]
    static func verb(_ line: String) -> String { String(line.prefix(while: { !$0.isWhitespace }).prefix(24)) }
    static func uptime() -> Double { ProcessInfo.processInfo.systemUptime }

    func backend(for command: WireCommand) -> Executor? {
        guard !stopped else { return nil }
        if command.mode == InputMode.dryRun.rawValue { return simulation }
        guard command.mode == config.mode.rawValue,
              config.mode != .drive || config.driveConsent else { return nil }
        return executor
    }

    var queue: [WireCommand] = []
    var inFlight: WireCommand?
    /// Input this session started and has not finished: a command queued or
    /// running, or a key or mouse button still held. Stop clears all of it.
    public var inputUnfinished: Bool { inFlight != nil || !queue.isEmpty || !executor.held.isEmpty }
    let work = DispatchQueue(label: "freefall.exec")
    /// The task whose opens decide where web links go (Executor.openedApp).
    var openedForTask: String?

    /// Which task now owns Executor.openedApp after an update, and whether
    /// the remembered app must be forgotten. A new task starts empty. When
    /// the tracked task ends, a later direct link must not inherit its
    /// browser, also when the same id becomes active again. Another task
    /// ending changes nothing.
    static func linkBrowserOwner(tracked: String?, id: String, state: String) -> (owner: String?, forget: Bool) {
        if state == "active" { return id == tracked ? (tracked, false) : (id, true) }
        if id == tracked, state == "done" || state == "stopped" { return (nil, true) }
        return (tracked, false)
    }
    let axWork = DispatchQueue(label: "freefall.ax")
    public private(set) var live: LiveState?
    /// Whether the app's microphone is capturing right now (push to talk
    /// held, or Live on). The app owns the microphone, so it answers; nil
    /// counts Live alone. Read on the main thread, where brain events land.
    public var microphoneOpen: (() -> Bool)?
    lazy var voice = VoicePlayer()
    /// Overlay text in the trace (synthetic test sessions only; see AppState.logRecognizedSpeech).
    public var traceOverlayText = false
    var voiceDropped = 0
    var lastState: ClientState?
    var lastFocus: (role: String, title: String, context: String)?
    var lastFocusAfter: String?  // the last command run when `lastFocus` was read
    var lastRanCmd: String?  // cmd_id of the last command this client finished
    var seenCmds = SeenCommands()  // each cmd_id runs once per session
    var focusReadGeneration = 0
    var lastFocusPID: pid_t?
    var readingFocus = false
    var stateTimer: Timer?
    /// The brain answered session.created and, for the brain the app
    /// started, proved it holds the owner token. Until then nothing leaves
    /// this client but session.create, and nothing the brain sends runs.
    var brainVerified = false
    /// The owner proof the brain must send back (nil: no owner token, any brain).
    var expectedBrainProof: String?
    /// Events, frames, audio and state may go to the brain, and its events
    /// run. With an owner token only once the brain proved it; a brain the
    /// user chose (no token) as before, though capture still waits for
    /// session.created.
    var mayTalk: Bool { brainVerified || config.ownerToken == nil }

    /// Speaks `say` lines and shown answer cards; nil = silent. Replaceable (tests use a fake).
    public var speaker: SpeechEngine? { didSet { refreshSpeakingSource() } }
    /// Says waiting approvals out loud (voice approvals). Made on first use;
    /// replaceable (tests use a fake).
    public var announcer: AnnouncementVoice?
    /// The approval being said out loud and how many of its lines are still
    /// to finish; Live voice from the brain is dropped meanwhile.
    var announcing: (id: String, lines: Int)?
    /// Approvals this client closed itself, and whether it approved them
    /// (a brain's later spoken answer for one is a conflict: `confirmResolved`).
    var closedConfirms: [String: Bool] = [:]
    /// When the talk keys went down (systemUptime), for input.audio.end's talk_ms.
    var talkStart: Double?

    /// For a drawing at a point: the window under it (the drawing follows it)
    /// and the password fields of the app to check (frames only). Tests
    /// replace it so they never read the real screen.
    public var drawLookup: (_ at: CGPoint, _ pid: pid_t?, _ window: Bool) -> (window: (id: UInt32, origin: CGPoint, pid: pid_t)?, fields: [CGRect]) = { p, pid, window in
        let win = window ? DrawOverlayController.window(at: p) : nil
        let owner = pid ?? win?.pid
        return (win, owner.map { SecureFields.rects(pid: $0) } ?? [])
    }

    public init(config: SessionConfig, overlay: OverlayController? = nil) {
        self.config = config
        confirmCountdown = config.confirmCountdown
        speakLive = config.speakLive
        self.overlay = overlay
        executor = Executor(mode: config.mode, targetApp: config.targetApp, clock: clock)
        executor.restrictClicksToTarget = config.captureMode.restrictsClicks(targetApp: config.targetApp)
        simulation.targetApp = config.targetApp  // element commands check the target even in dry-run
        connection = BrainConnection(url: config.brainURL)
        history = FrameHistory(staleMs: config.staleMs)
        let browser: () -> URL? = { [weak self] in
            guard let self, let target = self.config.targetApp else { return nil }
            let bound = self.capturer?.bound
            guard !self.config.isPrivate || bound != nil,
                  let bundle = AXSearch.app(target: target, bound: bound)?.bundleURL?.standardizedFileURL else { return nil }
            // Only an app registered for both web schemes, never an arbitrary URL handler.
            for scheme in ["https", "http"] {
                guard let sample = URL(string: "\(scheme)://example.com"),
                      NSWorkspace.shared.urlsForApplications(toOpen: sample).contains(where: { $0.standardizedFileURL == bundle })
                else { return nil }
            }
            return bundle
        }
        executor.targetBrowser = browser
        // Private Drive types only while the app capture is bound to is in front.
        // Element checks in dry-run resolve the same bound process.
        let boundTarget: () -> ProcessIdentity? = { [weak self] in
            guard let self, self.config.isPrivate else { return nil }
            return self.capturer?.bound
        }
        executor.boundTarget = boundTarget
        simulation.boundTarget = boundTarget
        simulation.targetBrowser = browser
        if let s = config.speech { setSpeech(s, key: config.speechKey) }
    }

    // MARK: - Hands-free

    /// Hands-free listening on this Mac: on, the open microphone's audio goes
    /// to the brain only while Freefall is not speaking (and EchoGate.tail
    /// after). The microphone's thread reads it, the main thread sets it.
    final class HandsFreeAudio: @unchecked Sendable {
        private let lock = NSLock()
        private var on = false
        private var gate = EchoGate()
        private var speakingNow: () -> Bool = { false }

        func set(on value: Bool) { lock.withLock { on = value; gate = EchoGate() } }
        func set(speaking source: @escaping () -> Bool) { lock.withLock { speakingNow = source } }
        var isOn: Bool { lock.withLock { on } }
        var speaking: Bool { lock.withLock { on && speakingNow() } }
        /// (send the chunk, speaking changed). Always send while off.
        func admit(now: TimeInterval) -> (send: Bool, changed: Bool) {
            lock.withLock { on ? gate.admit(speaking: speakingNow(), now: now) : (true, false) }
        }
    }

    let handsFreeAudio = HandsFreeAudio()
    /// The connected brain understands handsfree.set (session.created); nil before it says.
    public private(set) var brainHandsFree: Bool?
    public var handsFreeOn: Bool { handsFreeAudio.isOn }

    /// Turn hands-free on or off on the brain. The app opens or closes the microphone.
    public func setHandsFree(_ on: Bool) {
        // An older brain would refuse an event it does not know.
        guard brainHandsFree == true else { handsFreeAudio.set(on: false); return }
        // A push to talk recording kept for the on-device fallback must never be
        // replayed as a hands-free request later (review): drop it either way.
        talk.begin(keeping: false)
        _ = talk.take()
        handsFreeAudio.set(on: on)
        refreshSpeakingSource()
        events.trace("handsfree.requested", ["on": String(on)])
        send(EventType.handsFreeSet, HandsFreeSet(on: on))
        publishState(force: true, pollFocus: false)
    }

    /// What says Freefall's voice is playing: the speaker of the moment
    /// (spoken replies, answer cards). Live, with its own voice, is never on
    /// together with hands-free.
    func refreshSpeakingSource() {
        let engine = speaker
        handsFreeAudio.set(speaking: { [weak engine] in engine?.isSpeaking == true })
    }

    /// Swap the voice (Settings > Voice changed): stops the old one first.
    public func setSpeech(_ settings: SpeechSettings?, key: () -> String?) {
        if speaker != nil { events.trace("speech.stop_requested", ["reason": "settings_changed", "engine": speaker?.name ?? "none"]) }
        speaker?.stop()
        speaker = settings.flatMap { Speech.make($0, openAIKey: key) }
        if let sys = speaker as? SystemSpeech { sys.onTrace = { [weak self] n, f in DispatchQueue.main.async { self?.events.trace(n, f) } } }
        if let cloud = speaker as? OpenAISpeech, let sys = cloud.fallback as? SystemSpeech {
            sys.onTrace = { [weak self] n, f in DispatchQueue.main.async { self?.events.trace(n, f) } }
        }
        if let cloud = speaker as? OpenAISpeech {
            cloud.onError = { [weak self] m in DispatchQueue.main.async { self?.events.log(m) } }
        }
    }

    /// Silence now (talk shortcut, Esc). Queued lines are dropped too.
    public func stopSpeaking(reason: String = "unspecified") {
        events.trace("speech.stop_requested", ["reason": reason, "engine": speaker?.name ?? "none"])
        speaker?.stop()
    }

    /// The user's Esc (the input tap, any app in front) while a confirmation
    /// is up: it answers no, and it is not the first half of Esc twice
    /// (`UserInputTap.answerEscape`), so declining one question and then
    /// the next never stops the task. Returns whether a pill was answered.
    func escapeAnswersPill() -> Bool {
        guard let m = overlay?.model, m.confirm != nil else { return false }
        m.answerConfirm(false, source: .key)
        return true
    }

    /// Control-Return (the global hotkey, registered only while a pill is
    /// up) approves it: the same 0.5 s settle as a click, and never from
    /// input Freefall posted (`keyApprovalInjected`).
    /// `pressedAt`: BuddyModel.now when the hotkey went down (the settle counts from it).
    public func approvePillFromHotkey(pressedAt: Double? = nil) {
        guard let m = overlay?.model, m.confirm != nil else { return }
        let why = Self.keyApprovalInjected(lastReturn: tap?.lastReturn, now: clock.now(),
                                           posting: InjectedInput.shared.posting)
        m.answerConfirm(true, source: .key, injected: why, at: pressedAt)
    }

    /// Why a Control-Return hotkey press is not the user's, or nil: the
    /// executor was posting input, or the newest Return the input tap saw
    /// (any modifiers) was one Freefall posted, in the last second.
    static func keyApprovalInjected(lastReturn: UserInputTap.KeySeen?, now: Double, posting: Bool) -> String? {
        if posting { return "Freefall was posting input" }
        if let r = lastReturn, r.ours, now - r.time < 1 { return "the Return was posted by Freefall" }
        return nil
    }

    /// A confirmation that ended without the user's answer: said aloud when
    /// spoken replies are on (Live speaks for itself), and logged.
    func notApproved(_ line: String) {
        var spoken: Set<String> = []
        _ = speak(line, remember: &spoken)
        events.log(line)
    }

    /// One Esc: stop talking and wipe the drawings (the brain hears it).
    /// Esc twice still stops everything.
    func escapePressed() {
        stopSpeaking(reason: "escape")
        stopAnnouncing(reason: "escape")
        overlay?.model.clearInk()
        overlay?.drawing.store.clear(byUser: true)
    }

    /// What this client tells the brain it can do.
    var capabilities: [String] {
        var c = Freefall.capabilities
        c.append("ax.focus")
        if config.captureMode == .screen && config.targetApp == nil && config.mode == .drive {
            c.append("ax.foreground_elements")
        }
        if overlay != nil {
            c.append("draw")
            if config.drawingsVisible && config.captureMode == .screen && !config.isPrivate { c.append("draw.visible") }
        }
        return c
    }

    // MARK: - Lifecycle

    public func start() {
        KeyboardLayout.shared.warmUp()
        connection.onOpen = { [weak self] in self?.opened() }
        connection.onEvent = { [weak self] in self?.handle($0) }
        connection.onMedia = { [weak self] m in
            guard let self, self.mayTalk, m.kind == .voice else { return }
            if self.announcing != nil {
                // Freefall is saying an approval out loud: the model's voice
                // waits (dropped), so the line is heard alone.
                self.voiceDropped += m.payload.count
                if self.voiceDropped == m.payload.count { self.events.trace("speech.live_chunk_dropped", ["why": "confirm_announcement"]) }
                return
            }
            guard self.speakLive, !self.stopped else {
                self.voiceDropped += m.payload.count
                if self.voiceDropped == m.payload.count {
                    self.events.trace("speech.live_chunk_dropped", ["why": self.stopped ? "stopped" : "spoken_replies_off"])
                }
                return
            }
            self.voiceDropped = 0
            if self.voice.onTrace == nil {
                self.voice.onTrace = { [weak self] n, f in DispatchQueue.main.async { self?.events.trace(n, f) } }
            }
            self.voice.play(m.payload)
        }
        connection.onClose = { [weak self] why in
            self?.events.disconnected(why)
            self?.close()
        }
        // Connect only after the takeover tap is installed in drive mode.
        if config.inputTap || config.mode == .drive {
            let t = UserInputTap(clock: clock)
            t.tolerance = config.takeoverTolerance
            t.agentBusy = { [weak self] in self?.acceptsTakeover ?? false }
            t.onDecision = { [weak self] d, input in
                DispatchQueue.main.async {
                    // What took over, by kind only (never which key): a halt
                    // with scope user-input said nothing about its cause.
                    if d != .ignore { self?.events.trace("client.takeover", ["input": input.kind.rawValue, "decision": "\(d)"]) }
                    self?.userInput(d)
                }
            }
            t.onEscape = { [weak self] in
                DispatchQueue.main.async { self?.escapePressed() }
            }
            // The tap runs on the main run loop: the pill is answered at once.
            t.answerEscape = { [weak self] in self?.escapeAnswersPill() ?? false }
            if !t.start() {
                if config.mode == .drive {
                    events.disconnected(InputReadiness.driveNeedsInputMonitoring)
                    return
                }
                events.log("input tap unavailable; user takeover detection is off")
            }
            tap = t
        } else {
            events.log("input tap off for this session")
        }
        connection.connect()
        overlay?.model.onStop = { [weak self] in self?.requestStop() }
        // Diagnostics: everything the pill and bubble show near the pointer
        // (labels, "did not run" lines, approvals, auto-declines, local notes).
        // Text only when the session logs synthetic text; otherwise its length.
        overlay?.model.onShown = { [weak self] kind, text in
            guard let self else { return }
            var f = ["kind": kind, "chars": String(text.count)]
            if self.traceOverlayText { f["text"] = String(text.prefix(200)) }
            self.events.trace("overlay.shown", f)
        }
        overlay?.model.onLog = { [weak self] line in
            self?.events.log(line)
            self?.events.trace("overlay.log", ["line": String(line.prefix(160))])
        }
        wireConfirmations()
        overlay?.model.onNotApproved = { [weak self] line in self?.notApproved(line) }
        overlay?.drawing.store.onEvent = { [weak self] e in
            guard let self, !self.stopped else { return }
            self.send(EventType.drawEvent, e)
        }
        installCrashRelease()
    }

    public func close() {
        // The brain will not hear an answer any more: the question goes too.
        overlay?.model.endConfirm("session_closed", notice: false)
        stopped = true
        closed = true
        connection.onEvent = nil
        connection.onOpen = nil
        connection.onClose = nil
        halt(nack: nil)
        (appObservers + screenObservers).forEach { NSWorkspace.shared.notificationCenter.removeObserver($0) }
        appObservers.removeAll()
        screenObservers.removeAll()
        capturing = true  // no more retries
        captureRestart?.cancel()
        captureRestart = nil
        capturer?.stop()
        // Electron apps and browsers asked for their accessibility tree go
        // back as they were: here, not on a capture restart inside the session.
        if capturer != nil { SecureFieldMask.restoreManualAccessibility() }
        tap?.stop()
        stateTimer?.invalidate()
        blankTimer?.invalidate()
        connection.close()
    }

    func opened() {
        let displays = Displays.all().map(Displays.info)
        let create = SessionCreate(displays: displays, mode: config.mode, inputBackend: executor.inputBackend, targetApp: config.targetApp,
                                   capture: config.captureMode, confirmations: config.confirmations, capabilities: capabilities)
        var data = (try? JSONValue.from(create)) ?? [:]
        if case .object(var o) = data {
            o["drive_consent"] = .bool(config.driveConsent)
            if let token = config.ownerToken {
                // Prove the token without sending it, and ask the brain to prove it too.
                let nonce = BrainLaunch.newOwnerToken()
                o["owner_nonce"] = .string(nonce)
                o["owner_proof"] = .string(BrainLaunch.ownerProof(token: token, role: .app, nonce: nonce))
                expectedBrainProof = BrainLaunch.ownerProof(token: token, role: .brain, nonce: nonce)
            }
            data = .object(o)
        }
        connection.send(Envelope(type: EventType.sessionCreate, ts: clock.now(), data: data))
        events.log("connected to brain, mode \(config.mode.rawValue)")
        // A listener that never answers session.created gets nothing either;
        // the session ends instead of waiting forever.
        DispatchQueue.main.asyncAfter(deadline: .now() + createdTimeout) { [weak self] in
            guard let self, !self.brainVerified, !self.stopped else { return }
            self.events.log("no session.created in time; closing")
            self.events.disconnected(Self.noAnswer)
            self.close()
        }
    }

    /// How long the brain has to answer session.create.
    var createdTimeout: Double = 10
    public static let noAnswer = "The brain did not answer in time, so nothing was sent to it."

    /// session.created arrived. The brain the app started must prove it holds
    /// the owner token first; anything else listening on its port gets no
    /// frame, no state and no input.
    func created(_ c: SessionCreated) -> Bool {
        if let expected = expectedBrainProof {
            guard let proof = c.owner_proof, BrainLaunch.proofsMatch(proof, expected) else {
                events.log("brain did not prove it is the one this app started; closing")
                overlay?.model.showError("Another program answered as the brain")
                events.disconnected(Self.unverifiedBrain)
                close()
                return false
            }
        }
        brainVerified = true
        foregroundElementTables = c.foreground_elements == true && capabilities.contains("ax.foreground_elements")
        if config.captureEnabled {
            startCapture()
        } else if config.blankFrames {
            startBlankFrames()
        }
        stateTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.publishState() }
        return true
    }

    public static let unverifiedBrain = "Another program is answering on the brain's port and could not prove it is the brain Freefall started. Nothing was sent to it."

    /// A capturer for this session. A restart (Private mode retry) continues
    /// the numbering: the brain refuses a frame whose seq is not above the
    /// last one it has.
    func newCapturer() -> ScreenCapturer {
        let c = ScreenCapturer(options: configCapture(), clock: clock) { [weak self] f in
            DispatchQueue.main.async {
                self?.noteScreenFrame()
                self?.sendFrame(f)
            }
        }
        c.seq = max(c.seq, lastFrameSeq)
        return c
    }

    func startCapture() {
        let c = newCapturer()
        c.onLog = { [weak self] m in DispatchQueue.main.async { self?.events.log(m) } }
        c.onHold = { [weak self] why, since in
            DispatchQueue.main.async { self?.heldFrames(why, since: since) }
        }
        c.onError = { [weak self] e in
            DispatchQueue.main.async {
                self?.events.log(e)
                if e.contains("target app exited") { self?.capturing = false }
                if e == ScreenCapturer.needsAccessibility {
                    self?.overlay?.model.showError("Allow Accessibility to share the screen")
                    self?.events.error(ErrorEvent(code: "accessibility", message: e))
                }
            }
        }
        c.onStop = { [weak self, weak c] _ in
            DispatchQueue.main.async {
                guard let self, let c else { return }
                self.captureStopped(c)
            }
        }
        capturer = c
        capturing = true
        Task {
            do { try await c.start() } catch {
                await MainActor.run {
                    self.captureStartFailed(c, error: error, permitted: ScreenCapturer.hasPermission)
                }
            }
        }
        watchTargetApp()
        watchScreens()
    }

    /// Restarts since the system stopped capture, until a frame gets through;
    /// sets the next one's delay.
    var captureRestarts = 0
    var captureRestart: DispatchWorkItem?
    /// The displays sleep: a capture cannot start until they wake.
    var screensAsleep = false
    var screenObservers: [NSObjectProtocol] = []

    /// One second after the first stop in a row, doubling up to 30 seconds.
    static func captureRestartDelay(after restarts: Int) -> TimeInterval {
        min(30, pow(2, Double(min(restarts, 5))))
    }

    /// The system stopped a running capture: its display went to sleep, was
    /// unplugged, or was replaced (a closed MacBook puts a stand-in display in
    /// place of a sleeping monitor). Without a restart the brain keeps the
    /// last frame for good and the model acts on a picture of the lock
    /// screen.
    func captureStopped(_ source: ScreenCapturer) {
        guard restartsCapture(source), !source.stopped, captureRestart == nil else { return }
        scheduleCaptureRestart(of: source, why: "capture: stopped by the system")
    }

    /// A restart runs while the session is open and `source` is still its
    /// capture. The user's Stop pauses input, not capture: a restart goes
    /// ahead during it, so the user resumes onto the current screen.
    func restartsCapture(_ source: ScreenCapturer) -> Bool {
        !closed && capturer === source
    }

    /// Start capture again once the display system has settled, on the display
    /// the user is on then. Each try in a row waits longer, unless `delay`
    /// says otherwise; a newer schedule replaces a waiting one.
    func scheduleCaptureRestart(of source: ScreenCapturer, after delay: TimeInterval? = nil, why: String) {
        guard !closed else { return }
        captureRestart?.cancel()
        let wait = delay ?? Self.captureRestartDelay(after: captureRestarts)
        captureRestarts += 1
        events.log("\(why); restarting in \(Int(wait)) s")
        let work = DispatchWorkItem { [weak self, weak source] in
            guard let self else { return }
            self.captureRestart = nil
            guard let source, self.connection.isOpen, self.restartsCapture(source) else { return }
            source.stop()
            self.startCapture()
        }
        captureRestart = work
        DispatchQueue.main.asyncAfter(deadline: .now() + wait, execute: work)
    }

    /// A restart while the displays sleep fails (there is nothing to capture),
    /// and the system stops no stream when they wake. So: know when they
    /// sleep, and restart as soon as they wake.
    func watchScreens() {
        guard screenObservers.isEmpty else { return }
        let ws = NSWorkspace.shared.notificationCenter
        screenObservers = [
            ws.addObserver(forName: NSWorkspace.screensDidSleepNotification, object: nil, queue: .main) { [weak self] _ in
                DispatchQueue.main.async { self?.screensAsleep = true }
            },
            ws.addObserver(forName: NSWorkspace.screensDidWakeNotification, object: nil, queue: .main) { [weak self] _ in
                DispatchQueue.main.async { self?.screensWoke() }
            },
        ]
    }

    /// The displays woke: a capture the system stopped, waiting or failed,
    /// starts again after a second, not after its next wait.
    func screensWoke() {
        screensAsleep = false
        guard captureRestarts > 0, captureRestart != nil || !capturing, let c = capturer else { return }
        scheduleCaptureRestart(of: c, after: 1, why: "capture: the displays woke")
    }

    private var lastCaptureFailure: String?

    /// The socket can be healthy even when capture never produced a frame.
    /// Keep system error text and private app names out of the overlay.
    func captureStartFailed(_ source: ScreenCapturer, error: Error, permitted: Bool) {
        guard capturer === source, !source.stopped else { return }
        capturing = false
        let cause = error as NSError
        let message: String
        if !permitted {
            message = "Check Screen Recording permission"
        } else if cause.domain == "Freefall", cause.code == 2 {
            message = source.options.targetApp == nil ? "Choose an app to share" : "Show the shared app's window"
        } else {
            message = "Screen capture failed. Try reconnecting."
        }
        events.log("capture failed: \(cause.domain) (\(cause.code))")
        if captureRestarts > 0, permitted, !closed {
            // Restarting after a system stop: the display may sleep or not be
            // back yet. Try again instead of reporting what the user cannot
            // fix, and report only after about a minute of tries.
            if screensAsleep {
                events.log("capture: waiting for the displays to wake")
                return
            }
            scheduleCaptureRestart(of: source, why: "capture: restart failed")
            guard captureRestarts > 6 else { return }
        }
        // Launching any app can trigger a retry in Private mode.
        guard lastCaptureFailure != message else { return }
        lastCaptureFailure = message
        overlay?.model.showError(message)
        events.error(ErrorEvent(code: "capture_start", message: message))
    }

    /// False when target-app capture refused (app not on screen yet) or the
    /// bound process exited.
    var capturing = false
    var appObservers: [NSObjectProtocol] = []

    /// Private mode: when the target app launches (or relaunches) after the
    /// session started, or the user switches Space, try capture again. Each
    /// start() binds to the new process instance (pid + start time) from scratch.
    func watchTargetApp() {
        guard config.isPrivate, appObservers.isEmpty else { return }
        let ws = NSWorkspace.shared.notificationCenter
        let retry: (Notification) -> Void = { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                guard let self, self.connection.isOpen, !self.capturing else { return }
                self.capturer?.stop()
                self.events.log("capture: retrying target app")
                self.startCapture()
            }
        }
        appObservers = [
            ws.addObserver(forName: NSWorkspace.didLaunchApplicationNotification, object: nil, queue: .main, using: retry),
            ws.addObserver(forName: NSWorkspace.activeSpaceDidChangeNotification, object: nil, queue: .main, using: retry),
        ]
    }

    func configCapture() -> CaptureOptions {
        var o = config.capture
        if o.targetApp == nil { o.targetApp = config.targetApp }
        o.mode = config.captureMode
        // Screen mode: the display the user is working on (the pointer's).
        if o.mode == .screen, let d = Displays.containing(Displays.pointer) { o.displayID = d.id }
        return o
    }

    // MARK: - Outgoing

    func send<T: Encodable>(_ type: String, _ payload: T) {
        guard mayTalk, let data = try? JSONValue.from(payload) else { return }
        connection.send(Envelope(type: type, session: sessionID, ts: clock.now(), data: data))
    }

    public func resumeInput() {
        stopped = false
        spokenSays = []
        spokenAnswers = []
        tap?.resetKillSwitch()
    }

    /// `replay: true` (History's replay) asks the brain to start it as a
    /// model task: the title may be model text, so it is never remembered.
    public func sendText(_ text: String, replay: Bool = false) {
        resumeInput()
        send(EventType.inputTextAppend, InputTextAppend(text: text, replay: replay ? true : nil))
    }

    public func sendAudio(_ chunk: Data, seq: UInt32) {
        guard mayTalk else { return }
        let echo = handsFreeAudio.admit(now: ProcessInfo.processInfo.systemUptime)
        if echo.changed {
            // Tell the brain at once: it drops what it was hearing.
            DispatchQueue.main.async { [weak self] in self?.publishState(force: true, pollFocus: false) }
        }
        guard echo.send else { return }  // Freefall's own voice: never sent with the open mic
        talk.keep(chunk)
        connection.send(media: MediaFrame(kind: .pcm16, ts: clock.now(), seq: seq, payload: chunk))
    }

    /// This push to talk's audio, kept on this Mac only for the on-device
    /// fallback; replaced by the next push to talk. The microphone's thread
    /// appends while the main thread starts, ends and takes it: one lock.
    final class TalkAudio: @unchecked Sendable {
        private let lock = NSLock()
        private var pcm = Data()
        private var keeping = false

        func begin(keeping on: Bool) { lock.withLock { pcm = Data(); keeping = on } }
        func end() { lock.withLock { keeping = false } }
        func keep(_ chunk: Data) {
            lock.withLock {
                if keeping, pcm.count + chunk.count <= SpeechFallback.maxBytes { pcm.append(chunk) }
            }
        }
        /// The recording, emptied: used once. Empty while a push to talk is
        /// still held: the brain transcribes only released recordings, so an
        /// error that arrives then is about an earlier one, whose copy the
        /// held one has replaced (upstream #1731).
        func take() -> Data {
            lock.withLock {
                guard !keeping else { return Data() }
                defer { pcm = Data() }
                return pcm
            }
        }
        /// The brain refused the last released recording (busy or empty):
        /// it was never transcribed, so it must never be offered to the
        /// fallback of an earlier one. A push to talk begun since is kept.
        func refused() { lock.withLock { if !keeping { pcm = Data() } } }
        var copy: Data { lock.withLock { pcm } }
    }

    let talk = TalkAudio()
    /// The kept recording (tests).
    var talkPCM: Data { talk.copy }
    var saidOnDeviceNotice = false

    /// The brain could not transcribe this recording (`speech_fallback`):
    /// Apple's on-device speech tries the copy kept on this Mac. The text goes
    /// to the brain like a typed request; when nothing on this Mac can
    /// transcribe it, the brain's message (which says what to set up) shows.
    func transcribeOnDevice(_ pcm: Data, after e: ErrorEvent, generation expected: UUID) async {
        let recognizer = config.onDeviceSpeech
        let locale = config.speechLocale
        let choice = await SpeechFallback.choose(brainAsked: e.speech_fallback == true, recognizer: recognizer,
                                                 locale: locale, hasAudio: !pcm.isEmpty)
        var text: String?
        if choice == .appleOnDevice, let recognizer {
            text = try? await recognizer.transcribe(pcm, locale: locale)
        }
        let heard = text?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        await MainActor.run {
            guard !self.stopped, self.generation == expected else { return }
            self.finishOnDevice(heard, after: e)
        }
    }

    func finishOnDevice(_ text: String, after e: ErrorEvent) {
        guard !text.isEmpty else {
            overlay?.model.showError(CompanionNotice.error(code: e.code, message: e.message).short)
            events.error(e)
            return
        }
        events.log("push to talk: transcribed with Apple's on-device speech (\(e.message))")
        if saidOnDeviceNotice {
            overlay?.model.transcript(text)
        } else {
            saidOnDeviceNotice = true
            overlay?.model.say(SpeechFallback.notice)
        }
        resumeInput()
        send(EventType.inputTextAppend, InputTextAppend(text: text, spoken: true))
    }

    /// Push to talk pressed (not Live, which streams continuously).
    public func beginTalk() {
        talk.begin(keeping: config.onDeviceSpeech != nil)
        talkStart = ProcessInfo.processInfo.systemUptime
    }

    /// Push to talk released. Carries the pointer at that moment, so a spoken
    /// "click" (an instant command) lands where the user points. Typed text
    /// carries none: the pointer is then on the popover, not on the app.
    public func endAudio(ignoringModifierRelease modifiers: UInt64 = 0) {
        talk.end()
        spokenSays = []
        spokenAnswers = []
        if modifiers != 0 { tap?.ignoreModifierRelease(of: modifiers) }
        let p = Displays.pointer
        // How long the talk keys were held: the brain takes a spoken answer
        // to have begun no later than that.
        let held = talkStart.map { max(0, (ProcessInfo.processInfo.systemUptime - $0) * 1000).rounded() }
        talkStart = nil
        send(EventType.inputAudioEnd, InputAudioEnd(pointer: ClientState.Point(x: Double(p.x).rounded(), y: Double(p.y).rounded()),
                                                    talkMs: held))
    }

    public func taskAction(_ type: String, id: String) { send(type, ["task_id": id]) }

    /// Planner context from the local memory ("" clears it on the brain).
    public func setMemory(_ text: String) {
        send(EventType.memorySet, ["text": text.prefixScalars(WireLimits.memoryChars)])  // the brain refuses longer
    }

    /// An Insert to send once focus is back in the other app. A stop before
    /// then (Stop, Esc twice) cancels it (nil), even if input resumed since.
    public func prepareInsert(_ text: String) -> () -> Bool? {
        let ticket = generation
        return { [weak self] in
            guard let self, self.generation == ticket else { return nil }
            return self.insertAnswer(text)
        }
    }

    /// Ask the brain to type `text` into the focused field. It runs as a
    /// `type` command through the safety gate in the session's mode, and
    /// comes back down as a normal command. False when there is nothing to type.
    @discardableResult
    public func insertAnswer(_ text: String) -> Bool {
        guard let t = AnswerText.forInsert(text) else { return false }
        resumeInput()
        insertPending = true
        send(EventType.answerInsert, ["text": t])
        return true
    }

    /// Set while an Insert waits for its `type` line (the brain refuses an
    /// Insert while anything else runs, so the next `type` is the Insert's).
    var insertPending = false

    /// Tests replace this; the app asks macOS which app is frontmost.
    var targetFrontmostCheck: (() -> Bool)?

    func targetFrontmost() -> Bool {
        if let check = targetFrontmostCheck { return check() }
        guard config.targetApp != nil, let pid = executor.resolvedTargetPID() else { return false }
        return Apps.frontmost?.processIdentifier == pid
    }

    /// Private mode: Insert types only into the shared app. Background mode
    /// already types into that app's process alone; Drive types into the
    /// frontmost app, so there the shared app must be frontmost. Nil = allowed.
    static func insertRefusal(mode: InputMode, targetApp: String?, targetFrontmost: Bool) -> String? {
        guard let app = targetApp, !app.isEmpty, mode == .drive, !targetFrontmost else { return nil }
        return "off_target_app: Private mode inserts only into \(app); switch to it and try again"
    }

    /// Start the always-on live session (voice + screen). Audio then goes to
    /// the live model continuously via `sendAudio`; no `endAudio` needed.
    public func startLive(provider: String? = nil) {
        stopped = false
        tap?.resetKillSwitch()
        send(EventType.liveStart, LiveStart(provider: provider, speak: speakLive))
    }

    public func stopLive() {
        send(EventType.liveStop, [String: String]())
        voice.flush(reason: "live_stopped_by_client")
    }

    func answerAX(_ q: AXQuery) {
        if q.focus_only == true {
            readFocus { [weak self] in
                guard let self, self.mayTalk else { return }
                self.publishState(force: true, pollFocus: false)
                self.send(EventType.axResult, AXResult(queryID: q.query_id, app: nil, elements: []))
            }
            return
        }
        // A session with a target app answers about that target only (in
        // Private mode, the process the capture is bound to); the query's own
        // `app` is ignored: without a session target the read is the frontmost
        // app's, never another app the query names (upstream #2274).
        let target = config.targetApp
        let bound = config.isPrivate ? capturer?.bound : nil
        let mapping = latest
        let t0 = Date()
        axWork.async { [weak self] in
            let app = AXSearch.app(target: target, bound: bound)
            let (name, els) = AXSearch.elements(of: app, mapping: mapping, focusedWindowOnly: target == nil)
            let wins = AXSearch.windowRects(of: app, mapping: mapping, focusedWindowOnly: target == nil)
            DispatchQueue.main.async {
                guard let self else { return }
                self.send(EventType.axResult, AXResult(queryID: q.query_id, app: name, elements: els, windows: wins,
                                                          frame: mapping.map { [$0.shotW, $0.shotH] }))
                self.events.axQuery(q, els.count, Date().timeIntervalSince(t0) * 1000)
            }
        }
    }

    var blankTimer: Timer?

    /// Gray frames shaped like the main display (no pixels from the screen).
    /// With no active display (screen locked and asleep, or a headless
    /// machine) they take a fixed 1440 x 900 point shape instead.
    func startBlankFrames() {
        let display = Displays.all().first
            ?? DisplayGeometry(id: CGMainDisplayID(), x: 0, y: 0, widthPt: 1440, heightPt: 900, scale: 2)
        let map = Displays.mapping(for: display)
        guard let jpeg = Self.grayJPEG(width: map.shotW, height: map.shotH) else { return }
        var seq: UInt32 = 0
        let tick = { [weak self] in
            guard let self, !self.stopped else { return }
            seq &+= 1
            self.sendFrame(CapturedFrame(jpeg: jpeg, seq: seq, ts: self.clock.now(), width: map.shotW, height: map.shotH,
                                         display: display))
        }
        tick()
        blankTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in tick() }
    }

    static func grayJPEG(width: Int, height: Int) -> Data? {
        guard width > 0, height > 0,
              let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
        ctx.setFillColor(CGColor(gray: 0.85, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        guard let img = ctx.makeImage() else { return nil }
        return NSBitmapImageRep(cgImage: img).representation(using: .jpeg, properties: [.compressionFactor: 0.7])
    }

    func sendFrame(_ f: CapturedFrame) {
        guard connection.isOpen, mayTalk else { return }
        lastCaptureFailure = nil
        lastFrameSeq = max(lastFrameSeq, f.seq)
        // A frame goes out: whatever held frames before (even a capture that
        // was restarted while holding) is over.
        if framesHeld != nil { heldFrames(nil, since: 0) }
        connection.send(media: MediaFrame(kind: .jpeg, ts: f.ts, seq: f.seq, payload: f.jpeg))
        captureRestarts = 0
        send(EventType.mediaFrameMeta, f.meta)
        history.record(seq: f.seq, ts: f.ts, changedRect: f.changedRect, mask: f.changeMask)
        frames[f.seq] = f.mapping
        if frames.count > 64, let oldest = frames.keys.min() { frames[oldest] = nil }
        latest = f.mapping
        events.frame(f)
        refreshElements(seq: f.seq, mapping: f.mapping)
    }

    // MARK: element tables (ax.elements)

    var tables = ElementTableStore<AXNode>()
    var lastTable: (id: String, entries: [ElementEntry<AXNode>], size: [Int], truncated: Bool)?
    var foregroundElementTables = false
    var readingElements = false
    var pendingElements: (seq: UInt32, mapping: Mapping)?
    public private(set) var elementReads: [Double] = []  // ms per table read, for logs and benches

    /// After each frame, read the target app's element table for it and send
    /// it when it changed (else a short `unchanged` note, so the brain knows
    /// the table it has still holds for this frame). With a target app,
    /// the table holds that app's elements and nothing else (in Private mode,
    /// of the process instance the capture is bound to). Whole-desktop Drive
    /// reads only the frontmost app’s focused window. One read at a time;
    /// the newest frame waiting goes next.
    func refreshElements(seq: UInt32, mapping: Mapping) {
        guard (config.targetApp != nil || foregroundElementTables), !stopped else { return }
        let bound = capturer?.bound
        if config.isPrivate && bound == nil { return }
        if readingElements {
            pendingElements = (seq, mapping)
            return
        }
        readingElements = true
        let target = config.targetApp
        axWork.async { [weak self] in
            let t0 = Date()
            let app = AXSearch.app(target: target, bound: bound)
            let (entries, truncated) = ElementReader.table(of: app, mapping: mapping, focusedWindowOnly: target == nil)
            let ms = Date().timeIntervalSince(t0) * 1000
            DispatchQueue.main.async {
                guard let self else { return }
                self.readingElements = false
                self.elementReads.append(ms)
                if self.elementReads.count > 200 { self.elementReads.removeFirst(100) }
                self.publishTable(seq: seq, mapping: mapping, entries: entries, truncated: truncated)
                if let next = self.pendingElements {
                    self.pendingElements = nil
                    self.refreshElements(seq: next.seq, mapping: next.mapping)
                }
            }
        }
    }

    func publishTable(seq: UInt32, mapping: Mapping, entries: [ElementEntry<AXNode>], truncated: Bool) {
        guard connection.isOpen else { return }
        let size = [mapping.shotW, mapping.shotH]
        // Adding or removing a row beyond the limit can change only the truncation flag (upstream #2034).
        if let last = lastTable, last.size == size, last.truncated == truncated, ElementOrdering.sameTable(last.entries, entries) {
            let sameHandles = zip(last.entries, entries).allSatisfy({ CFEqual($0.ref.element, $1.ref.element) })
            if !foregroundElementTables || sameHandles {
                if !sameHandles {
                    // Same contents, new elements (the page re-rendered): keep the id the
                    // brain holds, but act on the live elements, never the destroyed ones.
                    tables.refresh(last.id, with: entries)
                    lastTable = (last.id, entries, size, truncated)
                    events.trace("client.table.refreshed", ["table": last.id, "rows": String(entries.count)])
                }
                send(EventType.axElements, AXElements(table: last.id, frameSeq: seq, frame: size, elements: nil, unchanged: true))
                return
            }
        }
        let id = tables.add(entries)
        lastTable = (id, entries, size, truncated)
        events.trace("client.table.sent", ["table": id, "rows": String(entries.count), "frame_seq": String(seq)])
        send(EventType.axElements, AXElements(table: id, frameSeq: seq, frame: size, elements: entries.map(\.info),
                                              truncated: truncated ? true : nil))
    }

    /// The label the overlay shows for the brain's `label`. "Listening" is
    /// the brain's resting label: it sends it between tasks whether or not
    /// anything is heard. It shows only while this client's microphone is
    /// capturing, and as idle otherwise (public #1242). A client that
    /// streams no microphone never shows it (public #1182).
    static func shownLabel(_ label: String, microphoneOpen: Bool) -> String {
        !microphoneOpen && label == AgentLabel.listening.rawValue ? AgentLabel.idle.rawValue : label
    }

    /// This client's microphone is capturing now: the app's answer
    /// (`microphoneOpen`) when it gives one, else whether Live is on.
    var microphoneCapturing: Bool {
        config.sendsMicrophone && (microphoneOpen?() ?? (live != nil))
    }

    /// The frontmost app name the brain may see (it goes into the planner's
    /// context): in Private mode only the target's own name, never another
    /// app's; on the whole screen, whichever app is in front.
    static func reportedFrontmost(name: String?, pid: pid_t?, hasTarget: Bool, targetPID: pid_t?) -> String? {
        guard hasTarget else { return name }
        guard let pid, let targetPID, pid == targetPID else { return nil }
        return name
    }

    /// The front app's bundle id for client.state, only while a key line
    /// would go to that same app (`keysPID`: `Executor.targetPID(at: nil)`).
    /// In Background mode keys go to the app last acted on, which need not be
    /// in front: a Return for a chat window behind must not borrow the
    /// exemption of the editor in front. Unknown or over 255 characters: nil.
    static func reportedBundle(_ bundle: String?, frontPID: pid_t?, keysPID: pid_t?) -> String? {
        guard let bundle, bundle.count <= 255, let frontPID, let keysPID, frontPID == keysPID else { return nil }
        return bundle
    }

    /// Frames held for a while (SecureFieldMask): the brain pauses until they
    /// flow again, and the user sees why.
    var framesHeld: (why: SecureFieldMask.Hold, since: Double)?
    /// The last frame seq sent this session, across capture restarts.
    var lastFrameSeq: UInt32 = 0

    /// When ScreenCaptureKit last delivered a real frame (never the gray
    /// self-test frames). Proof that Screen Recording works even when
    /// `CGPreflightScreenCaptureAccess()` says it does not.
    public private(set) var lastScreenFrameAt: Date?

    /// Called on the main queue for every captured screen frame.
    public func noteScreenFrame(at date: Date = Date()) {
        lastScreenFrameAt = date
    }

    func heldFrames(_ why: SecureFieldMask.Hold?, since: Double) {
        framesHeld = why.map { ($0, since) }
        if let why {
            events.log("frames held for \(Int(clock.now() - since)) s: \(why.rawValue)")
            overlay?.model.showError(why.overlayText)
        } else {
            events.log("frames flow again")
        }
        lastState = nil  // report the change now
        publishState(force: true)
    }

    public var voiceDiagnostics = false { didSet { if oldValue != voiceDiagnostics { publishState(force: true) } } }

    private func focusApp() -> NSRunningApplication? {
        let bound = config.isPrivate ? capturer?.bound : nil
        guard !config.isPrivate || bound != nil else { return nil }
        return AXSearch.app(target: config.targetApp, bound: bound)
    }

    private func readFocus(completion: (() -> Void)? = nil) {
        focusReadGeneration += 1
        let generation = focusReadGeneration
        let after = lastRanCmd
        let app = focusApp()
        let desktop = config.captureMode == .screen && config.targetApp == nil
        readingFocus = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let focus = AXPermission.trusted ? AXSearch.focus(of: app, allowSystemFocus: desktop) : nil
            DispatchQueue.main.async {
                guard let self else { return }
                if generation == self.focusReadGeneration {
                    self.readingFocus = false
                    self.lastFocus = focus
                    self.lastFocusAfter = after
                    self.lastFocusPID = app?.processIdentifier
                }
                completion?()
            }
        }
    }

    func publishState(force: Bool = false, pollFocus: Bool = true) {
        guard mayTalk else { return }
        let front = Apps.frontmost
        let p = Displays.pointer
        guard !busy || force else { return }
        let targetPID = config.targetApp.flatMap { t in capturer?.bound?.pid ?? ScreenCapturer.targetProcess(t)?.processIdentifier }
        let frontName = Self.reportedFrontmost(name: front?.localizedName, pid: front?.processIdentifier,
                                               hasTarget: config.isPrivate, targetPID: targetPID)
        // What Space or Return would press, for the brain's safety gate: read
        // only from the app AX may read (the target, else the frontmost app),
        // off the main thread so an app that hangs cannot stall the client;
        // the next report carries it.
        // Each read carries the last command that had run when it started
        // (`after_cmd`): the brain discards a read that a later focus-moving
        // command may have made stale, however late the read arrives.
        if pollFocus && !readingFocus { readFocus() }
        let currentPID = config.targetApp == nil ? front?.processIdentifier : targetPID
        let focus = AXPermission.trusted && currentPID != nil && currentPID == lastFocusPID && lastFocusAfter == lastRanCmd
            && (!config.isPrivate || capturer?.bound != nil) ? lastFocus : nil
        var s = ClientState(held: executor.held.names, frontmostApp: frontName, pointerX: p.x.rounded(), pointerY: p.y.rounded(),
                            axFocus: focus.map { ($0.role, $0.title) }, focusContext: focus?.context,
                            focusAfterCmd: lastFocusAfter)
        // Its bundle id under the same rule, and only while keys go to it:
        // the safety gate lets Return in a text area run only in a short list
        // of editor apps it names.
        s.frontmost_bundle = Self.reportedBundle(
            Self.reportedFrontmost(name: front?.bundleIdentifier, pid: front?.processIdentifier,
                                   hasTarget: config.isPrivate, targetPID: targetPID),
            frontPID: front?.processIdentifier, keysPID: executor.targetPID(at: nil, waitForLaunch: false))
        s.voice_diagnostics = voiceDiagnostics ? true : nil
        s.speaking = handsFreeAudio.isOn ? handsFreeAudio.speaking : nil
        s.frames_held = framesHeld?.why.rawValue
        s.frames_held_since = framesHeld?.since
        // Only on change, and the pointer only coarsely, to keep traffic low.
        var coarse = s
        coarse.pointer = .init(x: (p.x / 50).rounded() * 50, y: (p.y / 50).rounded() * 50)
        guard force || coarse != lastState else { return }
        lastState = coarse
        var data = (try? JSONValue.from(s)) ?? [:]
        if case .object(var o) = data {
            o["drive_consent"] = .bool(config.driveConsent)
            data = .object(o)
        }
        connection.send(Envelope(type: EventType.clientState, session: sessionID, ts: clock.now(), data: data))
    }

    // MARK: - Incoming

    func handle(_ env: Envelope) {
        // Before the brain is verified only session.created counts: no
        // command, AX query or confirmation from it runs.
        guard mayTalk || env.type == EventType.sessionCreated else { return }
        switch env.type {
        case EventType.sessionCreated:
            guard !brainVerified else { return }  // one per session
            if let c = try? env.payload(SessionCreated.self), created(c) {
                sessionID = c.session
                brainHandsFree = c.handsfree == true
                seenCmds.reset()  // a new session numbers its commands from 1 again
                events.connected(c)
            }
        case EventType.labelUpdated:
            if let l = try? env.payload(LabelUpdated.self) {
                // The first response can take seconds. A confirmation
                // is waiting for the user to click or type.
                planning = l.label == "Thinking" || l.label == "Working"
                if l.label == "Paused" || l.label == "Listening" {
                    takeoverPending = false
                    halt(nack: nil)
                }
                // Paused is a stop (spoken, a supersede, a takeover): the stopped task's
                // spoken answer must not talk over what comes next (pre-build review).
                if l.label == "Paused" { stopSpeaking(reason: "paused") }
                // "Paused" is the brain's stop (Stop, a request that
                // supersedes, a Live decline): it no longer waits on a
                // question still up. Other labels wait behind the pill.
                if l.label == "Paused" { overlay?.model.endConfirm("withdrawn_paused", notice: true) }
                overlay?.model.setLabel(Self.shownLabel(l.label, microphoneOpen: microphoneCapturing), detail: l.detail)
                events.label(l)
            }
        case EventType.commands:
            guard !takeoverPending else {  // old commands may still be in flight
                events.trace("client.cmd.refused", ["why": "takeover_pending"])
                return
            }
            if let c = try? env.payload(CommandsEvent.self) {
                // A command delivered again never runs twice; the brain
                // already has (or will get) the first run's result.
                let fresh = c.cmds.filter { cmd in
                    if seenCmds.take(cmd.cmd_id) { return true }
                    events.log("cmd \(cmd.cmd_id): delivered again, not run")
                    events.trace("client.cmd.duplicate_dropped", ["act": cmd.cmd_id])
                    return false
                }
                let now = Self.uptime()
                for cmd in fresh {
                    receivedAt[cmd.cmd_id] = now
                    events.trace("client.cmd.received", ["act": cmd.cmd_id, "verb": Self.verb(cmd.line),
                                                         "queue_depth": String(queue.count + (inFlight == nil ? 0 : 1)),
                                                         "frame_seq": cmd.frame_seq.map { String($0) } ?? "",
                                                         "element": cmd.element.map { "\($0.table)#\($0.n)" } ?? ""])
                }
                queue += fresh.map { var w = $0; if w.frame_seq == nil { w.frame_seq = c.frame_seq }; return w }
                pump()
            }
        case EventType.safetyStarted, EventType.safetyFinished:
            if let s = try? env.payload(SafetyEvent.self) {
                if env.type == EventType.safetyStarted { preview(s) }
                events.safety(s, env.type == EventType.safetyFinished)
                // Blocked, or allowed and then not sent after all (stale target,
                // repeat guard): no click comes, so the Drop goes back now.
                if s.outcome == "block" || s.withdrawn == true { overlay?.model.cancelPreview() }
                if s.withdrawn == true, let m = overlay?.model, let c = m.confirm, c.cmdID == s.cmd_id {
                    m.endConfirm("withdrawn", notice: true)  // the brain stopped waiting on it
                }
                if s.outcome == "block" { overlay?.model.showError(s.reason ?? "Blocked for safety") }  // showError fits it in 40
            }
        case EventType.confirmRequest:
            readingAnswerID = nil
            guard !takeoverPending else { return }
            if let r = try? env.payload(ConfirmRequest.self) { confirm(r) }
        case EventType.confirmResolved:
            if let r = try? env.payload(ConfirmResolved.self) { confirmResolved(r) }
        case EventType.inkDraw:
            if let i = try? env.payload(InkDraw.self) { ink(i) }
        case EventType.say:
            readingAnswerID = nil
            if let s = try? env.payload(SayEvent.self) { say(s.text) }
        case EventType.taskUpdated:
            readingAnswerID = nil
            if let t = try? env.payload(TaskUpdated.self) {
                let next = Self.linkBrowserOwner(tracked: openedForTask, id: t.task_id, state: t.state)
                openedForTask = next.owner
                if next.forget { work.async { [executor] in executor.openedApp = nil } }
                if t.state == "done", overlay?.model.state != .error { overlay?.model.set(state: .done) }
                if t.state == "active" { activeTaskID = t.task_id }
                else if activeTaskID == t.task_id { activeTaskID = nil }
                events.task(t)
            }
        case EventType.axQuery:
            if let q = try? env.payload(AXQuery.self) { answerAX(q) }
        case EventType.liveState:
            if let l = try? env.payload(LiveState.self) {
                live = l.on ? l : nil
                if !l.on { voice.flush(reason: "live_state_off") }
                overlay?.model.set(state: l.on && config.sendsMicrophone ? .listening : .idle)
                if let e = l.error { overlay?.model.showError(e) }
                events.liveState(l)
            }
        case EventType.handsFreeState:
            if let h = try? env.payload(HandsFreeState.self) {
                if !h.on { handsFreeAudio.set(on: false) }
                events.trace("handsfree.state", ["on": String(h.on), "refused": String(h.error != nil)])
                events.handsFreeState(h)
            }
        case EventType.liveDiagnostic:
            if voiceDiagnostics, let d = try? env.payload(LiveDiagnostic.self) { events.liveDiagnostic(d) }
        case EventType.liveTranscript:
            if let t = try? env.payload(LiveTranscript.self) {
                if t.role == "user" { overlay?.model.transcript(t.text) } else { overlay?.model.say(t.text) }
                events.liveTranscript(t)
            }
        case EventType.liveActivity:
            if let a = try? env.payload(LiveActivity.self) {
                if a.interrupted == true { voice.flush(reason: "provider_interrupted") }
                if a.who == "user", a.active, !busy, overlay?.model.confirm == nil { overlay?.model.set(state: .listening) }
                events.liveActivity(a)
            }
        case EventType.clockReport:
            if let c = try? env.payload(ClockReport.self) { events.clock(c) }
        case EventType.error:
            if let e = try? env.payload(ErrorEvent.self) {
                if e.code == "audio", e.speech_fallback == true, config.onDeviceSpeech != nil {
                    let pcm = talk.take()
                    if !pcm.isEmpty {
                        let expected = generation
                        Task { await self.transcribeOnDevice(pcm, after: e, generation: expected) }
                        return
                    }
                } else if e.code == "audio_busy" || e.code == "audio_empty" {
                    talk.refused()
                }
                if e.code == "insert" || e.code == "bad_event" { insertPending = false }  // that Insert will not come down
                if let c = overlay?.model.confirm, Self.keepsApproval(e.code) {
                    // A push to talk problem while an approval waits ("Not
                    // counted", "No speech heard"): the bubble says it and the
                    // pill stays for the answer. Showing it as an error
                    // would leave the waiting state, which declines.
                    overlay?.model.say(CompanionNotice.error(code: e.code, message: e.message).short)
                    // A spoken yes that did not count: said out loud too,
                    // then confirm.announced again (the brain counts no yes
                    // said over this line either).
                    if e.code == "voice_answer" { announce(id: c.id, e.message) }
                    events.error(e)
                    return
                }
                // A plain line that fits; the app puts the whole reason in the answer card.
                overlay?.model.showError(CompanionNotice.error(code: e.code, message: e.message).short)
                events.error(e)
            }
        default:
            events.log("unhandled event \(env.type)")
        }
    }

    /// The gate is deciding a line that acts at a point: fly the Drop there
    /// now, so the user sees where it will act before the decision lands.
    /// Feedback only: nothing is posted until the line itself arrives, and
    /// the preview lands with no click ripple. A block, a declined or timed
    /// out confirmation, a withdrawn line or Stop takes it back
    /// (`BuddyModel.cancelPreview`).
    func preview(_ s: SafetyEvent) {
        guard !takeoverPending, !stopped, config.flyToTargets, let o = overlay,
              let p = Self.previewPoint(s, mapping: s.frame_seq.flatMap { frames[$0] } ?? latest) else { return }
        o.model.preview(to: p)
    }

    /// The global point a `computer.safety.started` target names, or nil.
    static func previewPoint(_ s: SafetyEvent, mapping: Mapping?) -> CGPoint? {
        guard let t = s.target, let m = mapping, t.x.isFinite, t.y.isFinite else { return nil }
        let g = m.toGlobal(t.x, t.y)
        return CGPoint(x: g.x, y: g.y)
    }

    /// Errors that leave a waiting approval pill up: push to talk problems,
    /// which are no answer to it.
    static func keepsApproval(_ code: String) -> Bool {
        ["audio", "audio_empty", "audio_busy", "voice_answer"].contains(code)
    }

    /// The pill waits the shorter of the brain's countdown and Settings.
    /// A missing or nonsense value falls back to the default cap.
    static func confirmWait(requested: Double, limit: Double) -> Double {
        let cap = limit.isFinite && limit > 0 ? limit : SessionConfig.defaultConfirmCountdown
        let asked = requested.isFinite && requested > 0 ? requested : cap
        return min(asked, cap)
    }

    func confirm(_ r: ConfirmRequest) {
        events.trace("client.approval.received", ["confirm": String(r.confirm_id.prefix(12)),
                                                  "overlay": String(overlay != nil),
                                                  "overlay_visible": String(overlay?.isShowing ?? false)])
        if let o = overlay {
            o.model.requestConfirm(id: r.confirm_id, summary: r.summary,
                                   countdown: Self.confirmWait(requested: r.countdown_s, limit: confirmCountdown),
                                   cmdID: r.cmd_id)
            announce(id: r.confirm_id, Self.announcement(r.summary))
        } else {
            events.log("Confirmation denied because no confirmation panel is available")
            send(EventType.confirmReply, ConfirmReply(confirmID: r.confirm_id, approved: false))
        }
    }

    // MARK: - Approvals said out loud

    /// What Freefall says for a waiting approval: a fixed template around the
    /// brain's own summary of the line (the gate's line and its target),
    /// never anything a model wrote. A very long line is cut; the pill shows
    /// all of it.
    static func announcement(_ summary: String) -> String {
        var line = summary.split(whereSeparator: \.isNewline).joined(separator: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if line.count > 300 { line = String(line.prefix(300)) + "…, and more on the screen" }
        return "Freefall needs your OK: \(line). Say yes or no."
    }

    /// Say `text` for approval `id` (voice approvals on, its pill showing).
    /// The pill's countdown and Live's voice wait while it plays; once every
    /// line said for it finished, the brain hears confirm.announced. Stopped
    /// (Esc, the pill closed): nothing is sent.
    func announce(id: String, _ text: String) {
        guard config.voiceApprovals, !stopped, let m = overlay?.model, m.confirm?.id == id else { return }
        let voice: AnnouncementVoice
        if let a = announcer {
            voice = a
        } else {
            let s = config.speech
            voice = SystemAnnouncer(voice: s?.engine == .system ? s?.voice : nil, rate: s?.rate ?? 0.5)
            announcer = voice
        }
        if announcing?.id != id {
            if let other = announcing?.id { m.holdConfirm(id: other, false) }
            // The line is heard alone: Live's voice and say lines stop.
            self.voice.flush(reason: "confirm_announcement")
            stopSpeaking(reason: "confirm_announcement")
            announcing = (id, 0)
        }
        announcing?.lines += 1
        m.holdConfirm(id: id, true)
        events.trace("client.approval.announce", ["confirm": String(id.prefix(12)), "chars": String(text.count)])
        voice.announce(text) { [weak self] spoken in self?.announced(id: id, spoken: spoken) }
    }

    func announced(id: String, spoken: Bool) {
        guard var a = announcing, a.id == id else { return }
        a.lines -= 1
        if spoken, a.lines > 0 { announcing = a; return }
        announcing = nil
        voiceDropped = 0
        guard let m = overlay?.model, m.confirm?.id == id else { return }  // closed meanwhile: nothing to answer
        m.holdConfirm(id: id, false)
        guard spoken, let c = m.confirm else {
            events.trace("client.approval.announce_stopped", ["confirm": String(id.prefix(12))])
            return
        }
        let left = c.remaining(at: m.clock())
        events.trace("client.approval.announced", ["confirm": String(id.prefix(12)), "remaining_s": String(format: "%.1f", left)])
        send(EventType.confirmAnnounced, ConfirmAnnounced(confirmID: id, remainingS: (left * 10).rounded(.down) / 10))
    }

    /// The pill's answers go to the brain (confirm.reply), and its closing
    /// stops the line being said.
    func wireConfirmations() {
        overlay?.model.onConfirmDecision = { [weak self] id, decision in
            guard let self else { return }
            self.confirmClosed(id: id, approved: decision.hasPrefix("approved"))
            self.events.confirmDecision(id, decision)
        }
        overlay?.model.onConfirm = { [weak self] id, ok in
            self?.send(EventType.confirmReply, ConfirmReply(confirmID: id, approved: ok))
        }
    }

    /// Stop saying an approval out loud (Esc, the pill closed).
    func stopAnnouncing(reason: String) {
        guard let a = announcing else { return }
        events.trace("client.approval.announce_stop", ["confirm": String(a.id.prefix(12)), "reason": reason])
        announcing = nil
        voiceDropped = 0
        overlay?.model.holdConfirm(id: a.id, false)
        announcer?.stop()
    }

    /// The pill closed (answered, declined, timed out, left Waiting).
    func confirmClosed(id: String, approved: Bool) {
        if announcing?.id == id { stopAnnouncing(reason: "closed") }
        closedConfirms[id] = approved
        if closedConfirms.count > 32, let old = closedConfirms.keys.first(where: { $0 != id }) { closedConfirms[old] = nil }
    }

    /// The brain answered an approval by voice. The pill closes; when this
    /// client had already declined it (a click on Cancel, its countdown) the
    /// two answers crossed: the decline stands, so everything stops.
    func confirmResolved(_ r: ConfirmResolved) {
        events.trace("client.approval.resolved", ["confirm": String(r.confirm_id.prefix(12)),
                                                  "approved": String(r.approved), "source": r.source])
        if r.approved, overlay?.model.confirm?.id != r.confirm_id, closedConfirms[r.confirm_id] == false {
            events.trace("client.approval.conflict", ["confirm": String(r.confirm_id.prefix(12))])
            events.log("approval \(r.confirm_id.prefix(12)) declined here but approved by voice on the brain: stopping")
            userStop()
            overlay?.model.say("Stopped: that approval had closed.")
            return
        }
        overlay?.model.resolveConfirm(id: r.confirm_id, approved: r.approved,
                                      source: BuddyModel.ConfirmSource(rawValue: r.source) ?? .voice)
    }

    func ink(_ i: InkDraw) {
        guard let o = overlay, let m = latest else { return }
        let x = i.params["x"]?.double ?? 0, y = i.params["y"]?.double ?? 0
        let w = i.params["w"]?.double ?? i.params["r"].map { ($0.double ?? 10) * 2 } ?? 40
        let h = i.params["h"]?.double ?? w
        let a = m.toGlobal(x, y), b = m.toGlobal(x + w, y + h)
        let color = Theme.Palette.canopy
        o.model.draw(.init(shape: i.shape, rect: CGRect(x: a.x, y: a.y, width: b.x - a.x, height: b.y - a.y), color: color,
                           until: BuddyModel.now + Double(i.ttl_ms ?? 1200) / 1000, text: i.params["text"]?.string,
                           clip: inkClip(m)))
    }

    /// A `say` line: the bubble, and the voice unless Live is talking itself.
    func say(_ text: String) {
        overlay?.model.say(text)
        events.trace("speech.say", ["chars": String(text.count), "engine": speaker?.name ?? "none",
                                    "spoken": String(live == nil && !stopped && speaker != nil),
                                    "why_not": live != nil ? "live_voice" : stopped ? "stopped" : speaker == nil ? "spoken_replies_off" : ""])
        if !Self.covered(Self.spokenKey(text), by: spokenAnswers) { speak(text, remember: &spokenSays) }
        events.say(text)
    }

    /// Say lines and answer cards the voice spoke for this request (as
    /// `spokenKey`), so a reply the model sent both ways is heard once.
    /// Cleared when the user asks again.
    var spokenSays: Set<String> = []
    var spokenAnswers: Set<String> = []

    /// A shown answer card, spoken like a `say` line (unless a say line
    /// already spoke it). The card stays; Esc, the talk shortcut and Stop
    /// silence it as they do a say line.
    func speakAnswer(_ markdown: String) {
        let text = AnswerBlock.speakable(markdown)
        guard !Self.covered(Self.spokenKey(text), by: spokenSays) else { return }
        if speak(text, remember: &spokenAnswers) { events.log("spoke the answer card (\(text.count) chars)") }
    }

    /// The voice, unless Live is talking itself or the user stopped.
    @discardableResult
    func speak(_ text: String, remember: inout Set<String>) -> Bool {
        guard live == nil, !stopped, let speaker else { return false }
        speaker.speak(text)
        remember.insert(Self.spokenKey(text))
        return true
    }

    /// Words only, lowercased: "The **Search** box." and "the search box" match.
    static func spokenKey(_ text: String) -> String {
        text.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber }).joined(separator: " ")
    }

    /// Whether `key` was already spoken whole, within one of `keys`. A short
    /// line (under four words, "Done.") counts only as an exact repeat, so it
    /// is never silenced because the same word appeared inside a longer card.
    static func covered(_ key: String, by keys: Set<String>) -> Bool {
        guard !key.isEmpty else { return false }
        if key.split(separator: " ").count < 4 { return keys.contains(key) }
        return keys.contains { " \($0) ".contains(" \(key) ") }
    }

    /// Where ink may land: the target app's windows (the process the capture
    /// is bound to), else the frame's area. Global points.
    func inkClip(_ m: Mapping?) -> [CGRect]? {
        if config.targetApp != nil {
            guard let pid = capturer?.bound?.pid else { return m.map { [Self.area($0)] } ?? [] }
            return ScreenCapturer.windowBounds(pid: pid).map { CGRect(x: $0.x, y: $0.y, width: $0.w, height: $0.h) }
        }
        return m.map { [Self.area($0)] }
    }

    static func area(_ m: Mapping) -> CGRect {
        CGRect(x: m.display.x, y: m.display.y, width: m.display.widthPt, height: m.display.heightPt)
    }

    /// Point and draw lines: what they show, in global points (pure, testable).
    /// `area`: the element's frame for `#N` lines; `bounds`: its display.
    static func mark(for c: Command, mapping m: Mapping?, area: CGRect? = nil, at center: CGPoint? = nil,
                     bounds: CGRect? = nil) -> GuideMark? {
        func g(_ x: Int, _ y: Int) -> CGPoint? { m.map { let p = $0.toGlobal(Double(x), Double(y)); return CGPoint(x: p.x, y: p.y) } }
        switch c {
        case .pointAt(let x, let y, let label):
            guard let p = g(x, y) else { return nil }
            return GuideMark(kind: "point", point: p, rect: CGRect(origin: p, size: .zero), label: label)
        case .pointElement(_, let label):
            guard let p = center else { return nil }
            return GuideMark(kind: "point", point: p, rect: area ?? CGRect(origin: p, size: .zero), label: label)
        case .draw(let d):
            guard let place = DrawGeometry.place(d, mapping: m, element: d.element != nil ? area : nil, bounds: bounds) else {
                return d.shape == .answer || d.shape == .erase ? GuideMark(kind: d.shape.rawValue, label: d.text ?? d.id) : nil
            }
            let point = d.shape == .arrow || d.shape == .line ? place.points.last : place.anchor
            return GuideMark(kind: d.shape.rawValue, point: point, rect: place.rect, label: d.text)
        case .clearInk:
            return GuideMark(kind: "clear")
        default:
            return nil
        }
    }

    /// Show a point or `clear`. The overlay flies, the real pointer never moves.
    /// Draw lines go through `runDraw`, which can refuse them.
    func show(_ c: Command, mapping: Mapping?, outcome out: ExecOutcome) {
        guard let mark = Self.mark(for: c, mapping: mapping, area: out.area, at: out.cursor) else { return }
        events.guide(mark)
        guard let o = overlay else { return }
        let store = o.drawing.store
        let now = BuddyModel.now
        switch mark.kind {
        case "clear":
            o.model.clearInk()
            store.clear(byUser: false)
        case "point":
            guard let p = mark.point else { return }
            o.model.point(to: p)
            var below = p.y + 34  // under the companion, which lands on the point
            if let r = mark.rect, r.width > 2, r.height > 2 {  // an element: outline it too
                try? store.add(DrawItem(spec: DrawSpec(shape: .box), place: DrawPlacement(rect: r.insetBy(dx: -4, dy: -4)), start: now))
                below = max(below, r.maxY + 8)
            }
            if let label = mark.label, !label.isEmpty {
                try? store.add(DrawItem(spec: DrawSpec(shape: .label, text: label),
                                        place: DrawPlacement(rect: CGRect(origin: p, size: .zero), anchor: CGPoint(x: p.x, y: below)),
                                        start: now))
            }
        default:
            break
        }
    }

    private var activeTaskID: String?
    private var readingAnswerID: String?

    /// A draw line: place it, check it (drawing paused, password fields,
    /// limits), show it, then acknowledge. A refusal is an ordinary error
    /// (draw_secure_field, draw_limit, draw_paused); the brain only tells the
    /// model, the run goes on.
    func runDraw(_ cmd: WireCommand, _ spec: DrawSpec, mapping: Mapping?, element: (node: AXNode, frame: CGRect)?, ticket: UUID) {
        func done(_ out: ExecOutcome) { if generation == ticket { finish(cmd, out) } }
        guard let o = overlay else {
            done(ExecOutcome(ok: true, via: "overlay", postedAt: clock.now()))
            return
        }
        let store = o.drawing.store
        if spec.shape == .erase {
            if let name = spec.id {
                store.erase(name: name)
            } else if let place = DrawGeometry.place(spec, mapping: mapping) {
                store.erase(touching: place.rect)
            }
            events.guide(GuideMark(kind: "erase", label: spec.id))
            done(ExecOutcome(ok: true, via: "overlay", postedAt: clock.now()))
            return
        }
        let pointer = Displays.pointer
        let displays = Displays.all()
        var guess = pointer
        if let e = element {
            guess = CGPoint(x: e.frame.midX, y: e.frame.midY)
        } else if let m = mapping, spec.nums.count >= 2 {
            let g = m.toGlobal(Double(spec.nums[0]), Double(spec.nums[1]))
            guess = CGPoint(x: g.x, y: g.y)
        }
        let bounds = OverlayGeometry.display(for: guess, in: displays).map(OverlayGeometry.frame(of:))
        let placed = DrawGeometry.place(spec, mapping: mapping, element: element?.frame, bounds: bounds)
            ?? (spec.shape == .answer ? DrawPlacement(rect: CGRect(origin: pointer, size: .zero), anchor: pointer) : nil)
        guard let place = placed else {
            done(ExecOutcome(ok: false, error: "no_frame_mapping", via: "none"))
            return
        }
        if store.paused {
            done(ExecOutcome(ok: false, error: "draw_paused: the user turned drawing off", via: "none"))
            return
        }
        // The target the way capture binds it: the bound instance, a pid, a name.
        let targetPID = executor.resolvedTargetPID()
        let free = spec.shape == .answer && spec.nums.isEmpty && element == nil
        let task = activeTaskID
        let center = CGPoint(x: place.rect.midX, y: place.rect.midY)
        axWork.async { [weak self] in
            // The window it sits on (it follows that window), and that app's
            // password fields: frames only, never values, never sent.
            guard let self else { return }
            let pid = targetPID ?? element?.node.pid
            let found = free ? (window: nil, fields: []) : self.drawLookup(center, pid, element == nil)
            let win = found.window
            let covers = SecureFields.covers(place, shape: spec.shape, fields: found.fields)
            DispatchQueue.main.async {
                guard self.generation == ticket else { return }
                if covers {
                    done(ExecOutcome(ok: false, error: "draw_secure_field: never drawn over a password field", via: "none"))
                    return
                }
                var start = BuddyModel.now
                var drawTime = 0.45
                if spec.shape.isInk || spec.shape == .stroke {
                    let speed = Double(spec.speed ?? (spec.shape == .marker ? 900 : spec.shape == .stroke ? 1400 : 700))
                    drawTime = Polyline.duration(place.points, speed: speed)
                    if spec.shape.isInk { start += o.model.trace(place.points, duration: drawTime) }
                }
                let item = DrawItem(spec: spec, place: place, start: start, drawTime: drawTime, window: win?.id,
                                    onElement: element != nil)
                do {
                    if free, spec.id == nil, let task, task == self.activeTaskID {
                        self.readingAnswerID = try store.showAnswer(item, previous: self.readingAnswerID) { rect in
                            o.drawing.panels.contains { $0.isVisible && OverlayGeometry.frame(of: $0.display).intersects(rect) }
                        }
                    } else {
                        self.readingAnswerID = nil
                        try store.add(item, element: element?.node)
                    }
                } catch DrawError.limit(let why) {
                    done(ExecOutcome(ok: false, error: why, via: "none"))
                    return
                } catch {
                    done(ExecOutcome(ok: false, error: "draw_limit", via: "none"))
                    return
                }
                if let w = win { o.drawing.anchor(window: w.id, origin: w.origin) }
                self.events.guide(GuideMark(kind: spec.shape.rawValue,
                                            point: spec.shape == .arrow || spec.shape == .line ? place.points.last : place.anchor,
                                            rect: place.rect, label: spec.text))
                if spec.shape == .answer, let text = spec.text { self.speakAnswer(text) }
                done(ExecOutcome(ok: true, via: "overlay", postedAt: self.clock.now(), cursor: place.anchor))
            }
        }
    }

    // MARK: - Commands

    /// Run queued commands one at a time; acknowledge each.
    func pump() {
        guard inFlight == nil, !queue.isEmpty else { return }
        let cmd = queue.removeFirst()
        inFlight = cmd
        busy = true
        let started = Self.uptime()
        startedAt[cmd.cmd_id] = started
        events.trace("client.cmd.start", ["act": cmd.cmd_id, "verb": Self.verb(cmd.line),
                                          "queue_ms": receivedAt[cmd.cmd_id].map { String(Int((started - $0) * 1000)) } ?? ""])
        // An Insert's `type` line, checked before any backend is picked.
        if insertPending, case .type? = CommandParser.parse(cmd.line)?.command {
            insertPending = false
            let mode = cmd.mode.flatMap(InputMode.init(rawValue:)) ?? config.mode
            if let refusal = Self.insertRefusal(mode: mode, targetApp: config.targetApp, targetFrontmost: targetFrontmost()) {
                finish(cmd, ExecOutcome(ok: false, error: refusal, via: "none"))
                return
            }
        }
        guard let backend = backend(for: cmd) else {
            finish(cmd, ExecOutcome(ok: false, error: "mode_unavailable", via: "none"))
            return
        }
        let ticket = generation
        let mapping = cmd.frame_seq.flatMap { frames[$0] } ?? latest
        let parsed = CommandParser.parse(cmd.line, width: mapping?.shotW, height: mapping?.shotH)
        guard let p = parsed, let command = p.command else {
            var reason = "unparsed"
            if case .rejected(let r)? = parsed?.result { reason = r }
            finish(cmd, ExecOutcome(ok: false, error: "bad_command: \(reason)", via: "none"))
            return
        }
        if command.verb != "answer" && command.verb != "done" { readingAnswerID = nil }
        if command.element != nil {
            runElement(cmd, command, backend: backend, ticket: ticket)
            return
        }
        if case .copyRegion = command {
            // No screen point to act on, so no stale check: the picture is the
            // frame region the model chose, cut by the brain.
            finish(cmd, backend.copyPicture(cmd.image.flatMap { Data(base64Encoded: $0.png) }))
            return
        }
        // inspect posts no input, and the brain cuts its zoom from the turn's
        // own frame: a screen that changed since is not a reason to fail it
        // (public #938).
        // Mid-stroke (hold mouse, move, move...) the stroke's own ink changes
        // the screen under the next point: a move with the button down is not
        // checked, or every freehand drawing stopped after its first points
        // (upstream #1740). The move to the start point, before the press,
        // still is, and so is every click.
        let readsItsFrame: Bool = {
            switch command {
            case .inspect: return true
            case .move: return backend.held.button != nil
            default: return false
            }
        }()
        if !readsItsFrame, let pt = command.point, history.isStale(seq: cmd.frame_seq, now: clock.now(), point: pt) {
            finish(cmd, ExecOutcome(ok: false, error: "stale_target", via: "none"))
            return
        }
        // Never block the serial input queue (and therefore Stop) on a wait.
        if case .wait(let ms) = command {
            DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(ms)) { [weak self] in
                guard let self, self.generation == ticket else { return }
                self.finish(cmd, ExecOutcome(ok: true, via: "noop", postedAt: self.clock.now()))
            }
            return
        }
        if command.isShow {
            // Point and ink: the executor checks the mode (and posts nothing),
            // then the overlay shows it; the ack does not wait for the flight.
            let out = backend.execute(command, mapping: mapping)
            if out.ok, case .draw(let d) = command {
                runDraw(cmd, d, mapping: mapping, element: nil, ticket: ticket)
                return
            }
            if out.ok { show(command, mapping: mapping, outcome: out) }
            finish(cmd, out)
            return
        }
        // The action runs now; the Drop flies to the target alongside it.
        if let pt = command.point, let m = mapping, let o = overlay, config.flyToTargets {
            let g = m.toGlobal(Double(pt.x), Double(pt.y))
            o.model.fly(to: CGPoint(x: g.x, y: g.y))
        }
        work.async { [weak self] in
            // Stopped while this waited on the queue: post nothing.
            guard let self, self.generation == ticket else { return }
            let out = backend.execute(command, mapping: mapping)
            DispatchQueue.main.async {
                guard self.generation == ticket else { return }
                self.finish(cmd, out)
            }
        }
    }

    /// What the brain gets for one command: `error` and `observed` only,
    /// never `localNote`.
    /// `press #N` and friends: resolve N in the table the brain named, then
    /// re-read and act on the executor's queue (never on the main thread).
    func runElement(_ cmd: WireCommand, _ command: Command, backend: Executor, ticket: UUID) {
        guard let ref = cmd.element, ref.n == command.element, let entry = tables.lookup(table: ref.table, n: ref.n) else {
            events.trace("client.cmd.stale_reason", ["act": cmd.cmd_id, "why": cmd.element == nil ? "no element ref"
                : tables.lookup(table: cmd.element!.table, n: cmd.element!.n) == nil ? "table \(cmd.element!.table) or #\(cmd.element!.n) not held (latest \(tables.latest ?? "none"))"
                : "element number mismatch"])
            // An unknown or dropped table: the brain replans on a newer one.
            finish(cmd, ExecOutcome(ok: false, error: "stale_target", via: "none"))
            return
        }
        let mapping = latest
        if let o = overlay, let c = entry.snapshot.center, config.flyToTargets, !command.isShow {
            o.model.fly(to: CGPoint(x: c.x, y: c.y))
        }
        work.async { [weak self] in
            // Stopped while this waited on the queue: post nothing.
            guard let self, self.generation == ticket else { return }
            let out = backend.executeElement(command, node: entry.ref, expected: entry.snapshot, mapping: mapping,
                                             axOnly: cmd.ax_only == true || self.foregroundElementTables,
                                             isCurrent: { self.generation == ticket })
            DispatchQueue.main.async {
                guard self.generation == ticket else { return }
                if out.ok, case .draw(let d) = command, let area = out.area {
                    self.runDraw(cmd, d, mapping: mapping, element: (entry.ref, area), ticket: ticket)
                    return
                }
                if out.ok, command.isShow { self.show(command, mapping: mapping, outcome: out) }
                self.finish(cmd, out)
            }
        }
    }

    func commandResult(_ cmd: WireCommand, _ out: ExecOutcome) -> CommandResult {
        var obs = out.observedJSON
        if case .object(var o) = obs, !out.planned.isEmpty, config.mode == .dryRun {
            o["planned"] = .array(out.planned.prefix(12).map { .string($0.describe) })
            obs = .object(o)
        }
        return CommandResult(cmdID: cmd.cmd_id, ok: out.ok, at: out.postedAt ?? clock.now(), error: out.error, observed: obs)
    }

    func finish(_ cmd: WireCommand, _ out: ExecOutcome) {
        guard inFlight?.cmd_id == cmd.cmd_id else {  // NACKed meanwhile
            events.trace("client.cmd.result_discarded", ["act": cmd.cmd_id, "ok": String(out.ok), "why": "halted_before_finish"])
            return
        }
        var fields = ["act": cmd.cmd_id, "verb": Self.verb(cmd.line), "ok": String(out.ok), "via": out.via]
        if let e = out.error { fields["error"] = String(e.prefix(while: { $0.isLetter || $0 == "_" }).prefix(40)) }
        let end = Self.uptime()
        if let st = startedAt.removeValue(forKey: cmd.cmd_id) { fields["exec_ms"] = String(Int((end - st) * 1000)) }
        if let rc = receivedAt.removeValue(forKey: cmd.cmd_id) { fields["total_ms"] = String(Int((end - rc) * 1000)) }
        if case .object(let o) = out.observedJSON {
            for (k, v) in o where k.hasPrefix("scroll") || k.hasPrefix("focus") || k.hasPrefix("verified") || k == "detail" {
                if case .string(let sv) = v { fields["obs_" + k] = String(sv.prefix(60)) }
                else if case .number(let nv) = v { fields["obs_" + k] = String(nv) }
                else if case .bool(let bv) = v { fields["obs_" + k] = String(bv) }
            }
        }
        events.trace("client.cmd.finish", fields)
        inFlight = nil
        busy = !queue.isEmpty
        lastRanCmd = cmd.cmd_id
        send(EventType.commandResults, CommandResults(results: [commandResult(cmd, out)]))
        // The local note may name another app: log and show it, never send it.
        // While the model may see Freefall the pill can land in a frame, so
        // it then shows the error without the name (unless the error the
        // brain gets already says it, as for Freefall's own command box).
        if let note = out.localNote {
            events.log("cmd \(cmd.cmd_id): \(note)")
            let sent = out.error?.hasSuffix(note) == true
            if let o = overlay { o.model.showError(o.visibleToCapture && !sent ? "Blocked by another app" : note) }
        }
        events.commandDone(cmd, out)
        if !queue.isEmpty {
            DispatchQueue.main.async { [weak self] in self?.pump() }
        }
    }

    // MARK: - Stop paths

    func userInput(_ d: InputArbiter.Decision) {
        switch d {
        case .ignore: return
        case .interrupt: halt(nack: .userInput)
        case .killAll: requestStop()
        }
    }

    private func requestStop() {
        if let stop = events.stopRequested { stop() } else { userStop() }
    }

    public func userStop() {
        stopped = true
        halt(nack: .escape)
        overlay?.model.set(state: .paused, text: "Stopped")
    }

    /// Cancel pending work, release held input, tell the brain.
    func halt(nack scope: NackScope?) {
        // Stop, Esc twice or the user taking over ends a question still up
        // (a "no"); the brain's own labels (scope nil) do not.
        if let scope { overlay?.model.endConfirm("ended_\(scope.rawValue)", notice: false) }
        readingAnswerID = nil
        let interruptPlan = scope == .userInput && config.interruptsOnInput && planning && !takeoverPending
        planning = false
        overlay?.model.cancelPreview()  // nothing previewed runs after a stop
        let ids = ([inFlight] + queue.map { Optional($0) }).compactMap { $0?.cmd_id }
        events.trace("client.halt", ["scope": scope?.rawValue ?? "label_paused_or_listening", "in_flight": inFlight?.cmd_id ?? "",
                                     "queued": String(queue.count), "cancelled": ids.joined(separator: ",")])
        queue.removeAll()
        insertPending = false
        if scope == .escape {
            voice.flush(reason: "escape_stop")
            escapePressed()
        }
        inFlight = nil
        busy = false
        generation = UUID()
        talk.begin(keeping: false)
        let released = work.sync {
            simulation.releaseAll()
            return executor.releaseAll()
        }
        guard let scope else { return }
        if interruptPlan || !ids.isEmpty || scope == .escape || !released.isEmpty {
            if scope == .userInput { takeoverPending = true }
            send(EventType.inputNack, InputNack(scope: scope, cmdIDs: ids, released: released))
            events.log("nack \(scope.rawValue) cmds=\(ids) released=\(released)")
        }
    }

    /// Release held keys and buttons if the process dies with them down.
    func installCrashRelease() {
        ClientSession.current = self
        atexit { ClientSession.current?.executor.releaseAll() }
        guard Self.signalSources.isEmpty else { return }
        for sig in [SIGINT, SIGTERM, SIGHUP] {
            // A C signal handler must not call into Swift or post events:
            // GCD delivers the signal on a queue instead, once its default
            // action is ignored. Not the main queue, which a busy main
            // thread would hold up.
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: Self.signalQueue)
            source.setEventHandler {
                ClientSession.current?.releaseForExit()
                signal(sig, SIG_DFL)
                raise(sig)
            }
            source.resume()
            Self.signalSources.append(source)
        }
    }

    /// Release held input on the executor's queue, after any command in
    /// flight. A command that does not finish within a second does not keep
    /// the keys down: release them anyway, as the process is going.
    func releaseForExit() {
        let done = DispatchSemaphore(value: 0)
        work.async {
            _ = self.executor.releaseAll()
            done.signal()
        }
        if done.wait(timeout: .now() + 1) == .timedOut { _ = executor.releaseAll() }
    }

    /// Process-wide, installed once: sessions come and go.
    nonisolated(unsafe) static var signalSources: [DispatchSourceSignal] = []
    static let signalQueue = DispatchQueue(label: "freefall.signals")

    nonisolated(unsafe) static weak var current: ClientSession?
}
