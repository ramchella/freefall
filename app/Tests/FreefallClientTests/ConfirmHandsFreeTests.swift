import Foundation
import Testing

@testable import FreefallClient
@testable import FreefallCore

/// Hands-free answers to the confirmation pill. Ordinary label and state
/// updates never answer it; only the user (click, key, voice, VoiceOver), its
/// countdown, Stop/Esc/takeover, the session closing or the brain
/// withdrawing it end it. A question that ends without the user's answer
/// says so. Control-Return approves and one Esc declines from any app, with
/// the same refusals as a click. Offline: no tap, no hotkey, nothing posted.
@MainActor @Suite struct ConfirmHandsFreeTests {
    final class Box: @unchecked Sendable {
        var t = 100.0
        var answers: [(String, Bool)] = []
        var decisions: [String] = []
        var notices: [String] = []
        var shown: [String] = []
    }

    func model() -> (BuddyModel, Box) {
        let m = BuddyModel()
        let b = Box()
        m.clock = { b.t }
        m.injectedReason = { nil }  // no input from Freefall in these tests
        m.onConfirm = { id, ok in b.answers.append((id, ok)) }
        m.onConfirmDecision = { _, d in b.decisions.append(d) }
        m.onNotApproved = { b.notices.append($0) }
        m.onShown = { kind, _ in b.shown.append(kind) }
        return (m, b)
    }

    // MARK: (1) Ordinary updates never answer it

    @Test func labelsErrorsAndStateChangesNeverAnswerAPendingConfirmation() {
        let (m, b) = model()
        m.requestConfirm(id: "c1", summary: "Type in Comment", countdown: 30)
        m.setLabel("Thinking")
        m.setLabel("Working", detail: "Typing in Comment")
        m.showError("Another command failed")
        m.set(state: .done)
        m.say("Found it.")
        m.setLabel("Listening")
        #expect(m.confirm?.id == "c1" && b.answers.isEmpty && b.decisions.isEmpty)
        #expect(m.state == .waiting && m.labelText == "Waiting for you")  // the pill stays what is shown
        #expect(!b.shown.contains("confirm.auto_declined") && b.shown.contains("pill.held_for_confirm.listening"))
        // The user's answer closes it; the newest held label shows then.
        b.t += 1
        m.answerConfirm(false, source: .key)
        #expect(b.answers.count == 1 && b.answers[0] == ("c1", false))
        #expect(m.state == .listening && m.shownAfterConfirm == nil)
        #expect(b.notices.isEmpty)  // the user said no: nothing more to say
    }

    @Test func anApprovalStillShowsWorkingAfterHeldLabels() {
        let (m, b) = model()
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 30)
        m.setLabel("Listening")
        b.t += 1
        m.answerConfirm(true, source: .click)
        #expect(b.answers.count == 1 && b.answers[0] == ("c1", true) && m.state == .working)
    }

    // MARK: (2) It never vanishes silently

    @Test func anExpiredConfirmationSaysNotApproved() throws {
        let (m, b) = model()
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 3)
        m.setLabel("Listening")
        let start = try #require(m.confirm?.start)
        m.advance(pointer: .zero, now: start + 3.5)
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", false))
        #expect(b.decisions == ["expired"])
        #expect(b.notices == [BuddyModel.notApprovedLine] && m.bubble?.text == "Not approved: nothing was done.")
        #expect(b.shown.contains("confirm.ended") && b.shown.contains("bubble.say"))
        #expect(m.state == .listening)
    }

    @Test func aWithdrawnConfirmationSaysNotApprovedAndStopSaysNothing() {
        let (m, b) = model()
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 30)
        m.endConfirm("withdrawn", notice: true)
        #expect(b.answers.count == 1 && b.decisions == ["withdrawn"] && b.notices.count == 1)
        m.requestConfirm(id: "c2", summary: "Press Send", countdown: 30)
        m.endConfirm("ended_escape", notice: false)
        #expect(b.answers.count == 2 && b.answers[1] == ("c2", false) && b.notices.count == 1)
        m.endConfirm("ended_escape", notice: false)  // nothing up: nothing sent
        #expect(b.answers.count == 2)
    }

    // MARK: The session: which events end it

    func session() -> (ClientSession, BuddyModel, Box) {
        var cfg = SessionConfig()
        cfg.mode = .guide
        cfg.inputTap = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        let m = s.overlay!.model
        let b = Box()
        m.clock = { b.t }
        m.injectedReason = { nil }
        m.onConfirm = { id, ok in b.answers.append((id, ok)) }
        m.onConfirmDecision = { _, d in b.decisions.append(d) }
        m.onNotApproved = { b.notices.append($0) }
        return (s, m, b)
    }

    func ask(_ s: ClientSession, _ id: String, cmd: String) {
        s.handle(Envelope(type: EventType.confirmRequest, ts: 0,
                          data: ["confirm_id": .string(id), "cmd_id": .string(cmd), "summary": .string("type hello"),
                                 "countdown_s": .number(60)]))
    }

    @Test func brainEventsOtherThanAWithdrawalLeaveTheQuestionUp() {
        let (s, m, b) = session()
        ask(s, "k1", cmd: "c_1")
        #expect(m.confirm?.cmdID == "c_1" && m.confirm?.total == SessionConfig.defaultConfirmCountdown)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Listening"]))
        s.handle(Envelope(type: EventType.error, ts: 0, data: ["code": "bad_event", "message": "Another request is running"]))
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": false]))
        s.handle(Envelope(type: EventType.taskUpdated, ts: 0, data: ["task_id": "t0", "state": "done", "title": "other"]))
        s.handle(Envelope(type: EventType.safetyFinished, ts: 0, data: ["cmd_id": "c_0", "withdrawn": true]))  // another line
        #expect(m.confirm?.id == "k1" && b.answers.isEmpty && m.state == .waiting)
        // The brain withdraws this line: the question goes, and says so.
        s.handle(Envelope(type: EventType.safetyFinished, ts: 0, data: ["cmd_id": "c_1", "withdrawn": true]))
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("k1", false))
        #expect(b.decisions == ["withdrawn"] && b.notices == [BuddyModel.notApprovedLine])
    }

    @Test func pausedStopAndClosingEndTheQuestion() {
        let (s, m, b) = session()
        ask(s, "k1", cmd: "c_1")
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))  // the brain's stop
        #expect(m.confirm == nil && b.decisions == ["withdrawn_paused"] && b.notices.count == 1 && m.state == .paused)
        ask(s, "k2", cmd: "c_2")
        s.userStop()  // Stop, or Esc twice
        #expect(m.confirm == nil && b.decisions.last == "ended_escape" && b.notices.count == 1)
        #expect(m.state == .paused && m.labelText == "Stopped")
        ask(s, "k3", cmd: "c_3")
        s.close()
        #expect(m.confirm == nil && b.decisions.last == "session_closed" && b.answers.map(\.1) == [false, false, false])
    }

    @Test func notApprovedIsSpokenWithSpokenRepliesOn() {
        let (s, _, _) = session()
        let fake = FakeSpeech()
        s.speaker = fake
        s.notApproved(BuddyModel.notApprovedLine)
        #expect(fake.spoken == ["Not approved: nothing was done."])
    }

    // MARK: (3) Keys from any app

    @Test func oneEscWithAPillUpDeclinesItAndIsNotHalfOfAStop() {
        let (s, m, b) = session()
        let tap = UserInputTap(clock: SessionClock())
        tap.answerEscape = { s.escapeAnswersPill() }
        func esc(_ t: Double) -> InputArbiter.Decision { tap.handle(ObservedInput(kind: .keyDown, keyCode: 53, time: t)) }
        ask(s, "k1", cmd: "c_1")
        #expect(esc(10) == .ignore)
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("k1", false))
        #expect(b.decisions == ["declined_key"] && b.notices.isEmpty)
        // Review: Esc twice always stops everything, even when the first Esc
        // declined a pill and a new pill came up in between.
        ask(s, "k2", cmd: "c_2")
        #expect(esc(10.4) == .killAll)
        #expect(tap.arbiter.killSwitch.stopped)
        // Long after, one Esc with a pill up only declines it again.
        tap.resetKillSwitch()
        ask(s, "k3", cmd: "c_3")
        #expect(esc(20) == .ignore && m.confirm == nil)
    }

    @Test func freefallsOwnEscNeverAnswersThePill() {
        let (s, m, _) = session()
        let tap = UserInputTap(clock: SessionClock())
        tap.answerEscape = { s.escapeAnswersPill() }
        ask(s, "k1", cmd: "c_1")
        _ = tap.handle(ObservedInput(kind: .keyDown, keyCode: 53, userData: Freefall.eventTag, time: 10))
        #expect(m.confirm != nil)
    }

    @Test func controlReturnApprovesOnlyAfterTheSettleAndNeverFromFreefallsInput() {
        let (s, m, b) = session()
        ask(s, "k1", cmd: "c_1")
        // Within 0.5 s of the pill: ignored, like a click.
        b.t += 0.3
        m.answerConfirm(true, source: .key, injected: nil)
        #expect(m.confirm != nil)
        b.t += 0.5
        // Freefall's own Return, or the executor posting: ignored.
        let ours = UserInputTap.KeySeen(time: 5, ours: true)
        let why = ClientSession.keyApprovalInjected(lastReturn: ours, now: 5.2, posting: false)
        #expect(why == "the Return was posted by Freefall")
        m.answerConfirm(true, source: .key, injected: why)
        #expect(m.confirm != nil && b.answers.isEmpty)
        #expect(ClientSession.keyApprovalInjected(lastReturn: nil, now: 5, posting: true) == "Freefall was posting input")
        // The user's own key, or an old one of ours: it counts.
        #expect(ClientSession.keyApprovalInjected(lastReturn: .init(time: 5, ours: false), now: 5.1, posting: false) == nil)
        #expect(ClientSession.keyApprovalInjected(lastReturn: ours, now: 6.5, posting: false) == nil)
        // Review: a key waits 1 s (it may be the user's own Control-Return in their app).
        m.answerConfirm(true, source: .key, injected: nil)
        #expect(m.confirm != nil && b.answers.isEmpty)
        // And the settle counts from when the key was pressed, not when it is handled.
        b.t += 0.4
        m.answerConfirm(true, source: .key, injected: nil, at: b.t - 0.3)
        #expect(m.confirm != nil && b.answers.isEmpty)
        m.answerConfirm(true, source: .key, injected: nil)
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("k1", true))
        #expect(b.decisions == ["approved_key"])
    }

    @Test func theTapRemembersWhoseReturnItWas() {
        let tap = UserInputTap(clock: SessionClock())
        _ = tap.handle(ObservedInput(kind: .keyDown, keyCode: 36, userData: Freefall.eventTag, time: 3))
        #expect(tap.lastReturn == .init(time: 3, ours: true))
        _ = tap.handle(ObservedInput(kind: .keyDown, keyCode: 76, time: 4))
        #expect(tap.lastReturn == .init(time: 4, ours: false))
    }

    // MARK: (4) Countdown

    @Test func newInstallsWaitThirtySeconds() {
        #expect(SessionConfig().confirmCountdown == 30)
        #expect(ClientSession.confirmWait(requested: 60, limit: 0) == 30)
    }
}
