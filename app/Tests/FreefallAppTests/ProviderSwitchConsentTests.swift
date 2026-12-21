import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// Upstream #2050: switching to a model that sends to a company the stored
/// consent does not cover stopped the brain and returned, with no disclosure
/// and no new brain until Freefall was relaunched.
@MainActor @Test func switchingToAnUnconsentedProviderAsksAgainAndThenStartsTheBrain() {
    let s = onboardingState()  // consent covers the OpenAI planner
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    var specs: [String] = []
    s.ensureBrain = { [unowned s] _, _ in specs.append(s.brainProviderSpec) }  // never answers: no real brain
    var running = true
    var stops = 0
    s.brainIsRunning = { running }
    s.stopOwnBrain = { stops += 1; running = false }
    var disclosures = 0
    s.showDisclosure = { disclosures += 1 }
    s.session = ClientSession(config: SessionConfig())

    s.chooseModel("Anthropic")
    #expect(!s.disclosureAccepted)
    #expect(stops == 1, "nothing goes to the new company before the consent")
    #expect(s.session == nil)
    #expect(disclosures == 1, "the updated disclosure is shown")
    #expect(s.needsDisclosure)
    #expect(specs.isEmpty)

    s.acceptDisclosure()
    #expect(specs.count == 1, "accepting starts the brain with the new model")
    #expect(specs.first?.hasPrefix("anthropic:") == true)
}
