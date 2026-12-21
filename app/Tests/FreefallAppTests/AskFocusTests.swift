import Foundation
@testable import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

/// Opening the command box makes Freefall the active app. Whole-screen Drive
/// posts keys to the frontmost app, so a typed Drive request gives focus back
/// first; otherwise its keys land in Freefall's own prompt (upstream #2328, #1832).
@MainActor
private func askState(_ mode: InputMode, connected: Bool = true, driveConsent: Bool = true) -> (AppState, () -> Int) {
    let s = onboardingState()
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    s.driveConsent = driveConsent
    s.mode = mode  // before any session: a mode change reconnects an open one
    var yields = 0
    s.yieldFocus = { yields += 1 }
    if connected {
        s.session = ClientSession(config: SessionConfig())
        s.status = .connected
    }
    return (s, { yields })
}

@MainActor @Test func aTypedDriveRequestGivesFocusBackBeforeItIsSent() {
    let (s, _) = askState(.drive)
    var sentWhenYielded: [String]?
    var sent: [String] = []
    s.session?.connection.sentTap = { sent.append($0.type) }
    s.yieldFocus = { sentWhenYielded = sent }
    s.draft = "press 1 then h"
    s.ask("press 1 then h")
    #expect(sentWhenYielded == [], "focus goes back before the request leaves")
    #expect(sent == [EventType.inputTextAppend])
    #expect(s.draft.isEmpty)
}

@MainActor @Test func aDriveRequestQueuedWhileConnectingGivesFocusBack() {
    let (s, yields) = askState(.drive, connected: false)
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    s.ensureBrain = { _, _ in }  // still starting
    s.ask("type 60")
    #expect(s.status == .connecting && s.pendingText.count == 1)
    #expect(yields() == 1)
}

@MainActor @Test func focusStaysWhenNothingIsTypedIntoTheFrontmostApp() {
    for mode in [InputMode.background, .dryRun, .guide] {
        let (s, yields) = askState(mode)
        s.ask("scroll down")
        #expect(yields() == 0, "\(mode) posts no keys to the frontmost app")
    }
    // History's replay runs in Dry run, and a failed connect keeps the error in view.
    let (replay, replayYields) = askState(.drive)
    replay.ask("open Notes", replay: true)
    #expect(replayYields() == 0)
    let (bad, badYields) = askState(.drive, connected: false)
    bad.brainURL = "not a url"
    bad.ask("open Notes")
    #expect(badYields() == 0)
    // Without consent for Drive the request runs in Background.
    let (noConsent, noConsentYields) = askState(.drive, driveConsent: false)
    #expect(noConsent.effectiveMode == .background)
    noConsent.ask("open Notes")
    #expect(noConsentYields() == 0)
}

/// Two requests queued while connecting went out back to back on connect;
/// the brain runs one at a time, so the second was refused and its text,
/// already cleared from the field, was lost (upstream #1732, #1756).
@MainActor @Test func aSecondRequestWhileConnectingStaysInTheField() {
    let (s, _) = askState(.background, connected: false)
    s.autoStartBrain = true
    s.brainURL = "ws://127.0.0.1:8765/v1/session"
    s.ensureBrain = { _, _ in }  // still starting
    s.draft = "Read the report total"
    s.ask(s.draft)
    #expect(s.status == .connecting && s.pendingText.count == 1)
    #expect(s.draft.isEmpty)
    s.draft = "Find the invoice date"
    s.ask(s.draft)
    #expect(s.pendingText.map(\.text) == ["Read the report total"])
    #expect(s.draft == "Find the invoice date")
}

/// History's "Replay in Dry-run" keeps the unsent Ask draft (upstream #815).
@MainActor @Test func replayKeepsTheUnsentAskDraft() {
    let (s, _) = askState(.dryRun)
    s.draft = "Compare the reports"
    s.ask("Open Calendar", replay: true)
    #expect(s.draft == "Compare the reports")
    s.ask(s.draft)
    #expect(s.draft.isEmpty)
}
