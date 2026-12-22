import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// Start Live at launch (Settings > Voice): once per launch, the first
/// connection to a brain turns Live on as a click on Live would, through the
/// same consent and voice-local checks. Off by default.
@MainActor
struct LiveAtLaunchTests {
    /// An onboarded app on a local planner (every company accepted but Live's),
    /// and a session ready to report `session.created`.
    func app(liveAtLaunch: Bool = true) -> (AppState, ClientSession, () -> Int) {
        let state = onboardingState()
        state.provider = "Local"
        state.model = "qwen2.5vl:7b"
        // Accepted: what the app and the brain below name (OpenAI speech-to-text), not Live's model.
        state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: false) + ["OpenAI"]))
        state.onboarded = true
        state.liveAtLaunch = liveAtLaunch
        var disclosed = 0
        state.showDisclosure = { disclosed += 1 }
        let s = ClientSession(config: SessionConfig())
        state.session = s
        state.status = .connecting
        state.wire(s)
        return (state, s, { disclosed })
    }

    func connect(_ s: ClientSession, session: String = "s-1") {
        s.events.connected(SessionCreated(session: session, provider: "ollama:qwen2.5vl:7b", decider: "local",
                                          stt: "openai:gpt-4o-mini-transcribe", voice_local: false))
    }

    /// Asked for Live: its model's company is not accepted yet, so consent is
    /// asked first and nothing is opened or sent (setLive's own order).
    func askedForLive(_ state: AppState) -> Bool { state.wantsLive && state.needsDisclosure && !state.live }

    @Test func offByDefault() {
        let state = onboardingState()
        #expect(!state.liveAtLaunch)
        let (app, s, disclosed) = self.app(liveAtLaunch: false)
        connect(s)
        #expect(!app.wantsLive && !app.live && disclosed() == 0)
    }

    @Test func theChoiceIsKept() {
        let state = onboardingState()
        state.liveAtLaunch = true
        #expect(state.defaults.bool(forKey: LiveAtLaunch.defaultsKey))
    }

    @Test func theFirstConnectionTurnsLiveOn() {
        let (state, s, disclosed) = app()
        connect(s)
        #expect(askedForLive(state) && disclosed() == 1)
    }

    /// A reconnect or a brain restart later in the same launch does not turn
    /// Live back on after the user turned it off.
    @Test func onlyOncePerLaunch() {
        let (state, s, disclosed) = app()
        connect(s)
        state.wantsLive = false
        state.needsDisclosure = false
        connect(s, session: "s-2")
        #expect(!state.wantsLive && !state.live && disclosed() == 1)
    }

    @Test func neverDuringOnboardingOrItsFirstRun() {
        let (fresh, s1, d1) = app()
        fresh.onboarded = false
        connect(s1)
        #expect(!fresh.wantsLive && d1() == 0)

        let (firstRun, s2, d2) = app()
        firstRun.forcedMode = .dryRun
        connect(s2)
        #expect(!firstRun.wantsLive && d2() == 0)
    }

    /// The voice stays on this Mac: Live would stream it, so it stays off,
    /// silently (a click on Live would say why; nobody clicked).
    @Test func notWhileTheVoiceStaysOnThisMac() {
        let (state, s, disclosed) = app()
        state.speechModel = "whisper:small"
        connect(s)
        #expect(!state.wantsLive && !state.live && disclosed() == 0)
        #expect(state.overlay.model.state != .error)
    }

    @Test func theRule() {
        #expect(LiveAtLaunch.shouldStart(wanted: true, onboarded: true, firstRun: false, alreadyLive: false, voiceLocal: false))
        #expect(!LiveAtLaunch.shouldStart(wanted: false, onboarded: true, firstRun: false, alreadyLive: false, voiceLocal: false))
        #expect(!LiveAtLaunch.shouldStart(wanted: true, onboarded: false, firstRun: false, alreadyLive: false, voiceLocal: false))
        #expect(!LiveAtLaunch.shouldStart(wanted: true, onboarded: true, firstRun: true, alreadyLive: false, voiceLocal: false))
        #expect(!LiveAtLaunch.shouldStart(wanted: true, onboarded: true, firstRun: false, alreadyLive: true, voiceLocal: false))
        #expect(!LiveAtLaunch.shouldStart(wanted: true, onboarded: true, firstRun: false, alreadyLive: false, voiceLocal: true))
    }
}
