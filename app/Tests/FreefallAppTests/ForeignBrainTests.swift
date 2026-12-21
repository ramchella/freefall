import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// With "Start the brain automatically" on, a program the app did not start
/// that holds the brain's port gets no session: it could be another user's
/// process or a sandboxed app.
@MainActor
@Test func aListenerTheAppDidNotStartGetsNoSession() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    state.ensureBrain = { _, done in done(.alreadyRunning) }
    state.connect()
    let why = BrainLaunch.foreignListenerNote(url: "ws://127.0.0.1:8765/v1/session")
    #expect(state.session == nil)
    #expect(state.status == .unreachable(why))
    #expect(state.brainNote == why)
}

/// A brain someone else started held the port only for a while (a test run's
/// brain): the app retries, and its own brain starts once the port is free.
@MainActor
@Test func aPassingForeignListenerIsRetriedUntilOurBrainStarts() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://127.0.0.1:8765/v1/session"
    var outcomes: [BrainProcess.Outcome] = [.alreadyRunning, .alreadyRunning]
    var calls = 0
    state.ensureBrain = { _, done in calls += 1; done(outcomes.isEmpty ? .failed("stop here") : outcomes.removeFirst()) }
    state.scheduleReconnect = { _, work in work.perform() }
    state.connect()
    #expect(calls >= 3)  // retried past the clash, until our own start was tried
}

/// Auto-start on and a local address, but the brain the app started is not
/// running (it exited, or ensure reported it started and it died): no
/// session without the owner proof.
@MainActor
@Test func noSessionWithoutTheOwnBrainsToken() {
    let state = onboardingState()
    state.autoStartBrain = true
    state.brainURL = "ws://localhost:8765/v1/session"
    state.ensureBrain = { _, done in done(.started) }
    state.connect()
    #expect(state.session == nil)
    #expect(state.status == .unreachable(BrainLaunch.ownBrainMissingNote))
}
