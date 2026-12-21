import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// Follow-up to the #435 port: a mode change reconnects Live, and if the
/// brain then fails to start, Live must turn off and close the mic instead of
/// staying on and showing Listening with audio going nowhere.
@MainActor
@Test func liveTurnsOffWhenTheBrainFailsToStartOnReconnect() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    var starts = 0
    state.ensureBrain = { _, done in
        starts += 1
        done(.failed("The brain could not start."))
    }
    state.mode = .background
    state.session = ClientSession(config: SessionConfig())  // an open session, as when Live is on
    state.live = true
    state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: true)))  // Live's company accepted
    state.overlay.model.set(state: .listening)

    state.mode = .guide  // closes the session and reconnects because Live is on

    #expect(starts == 1)
    #expect(state.status == .unreachable("The brain could not start."))
    #expect(!state.live && state.liveDetail == nil)
    #expect(state.overlay.model.state != .listening)
}

/// Without Live the same failure leaves Live off and only reports the brain.
@MainActor
@Test func aFailedBrainStartWithoutLiveChangesNoLiveState() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    state.ensureBrain = { _, done in done(.failed("The brain could not start.")) }
    state.connect()
    #expect(state.status == .unreachable("The brain could not start.") && !state.live)
}

/// Without Live, a mode change closed the open session and left the app
/// "Not connected" until the next request (upstream #1359, #901, #1837).
/// The session it closed is replaced at once.
@MainActor
@Test func aModeChangeReconnectsAnOpenSessionWithoutLive() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    var starts = 0
    state.ensureBrain = { _, _ in starts += 1 }  // never finishes: no socket, no input tap
    state.mode = .background
    #expect(starts == 0 && state.status == .off)  // nothing was open, so nothing connects

    let old = ClientSession(config: SessionConfig())
    state.session = old
    state.mode = .guide

    #expect(starts == 1)
    #expect(state.status == .connecting)
    #expect(state.session !== old)
    #expect(!state.live)
}

/// Before the disclosure is accepted a mode change only ends the session: it
/// never opens a new one or asks for the disclosure by itself.
@MainActor
@Test func aModeChangeBeforeTheDisclosureOnlyEndsTheSession() {
    let state = onboardingState()
    state.consent = Disclosure.Consent()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    var starts = 0
    state.ensureBrain = { _, _ in starts += 1 }
    var disclosures = 0
    state.showDisclosure = { disclosures += 1 }
    state.mode = .background
    state.session = ClientSession(config: SessionConfig())

    state.mode = .guide

    #expect(starts == 0 && disclosures == 0)
    #expect(state.session == nil && state.status == .off)
}
