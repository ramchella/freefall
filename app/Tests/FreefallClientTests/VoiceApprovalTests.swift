import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Voice approvals, client side: the app says each approval out loud from
/// the brain's own summary, holds the pill's countdown and Live's voice while
/// it does, and only then tells the brain (confirm.announced). Offline: the
/// voice is a fake, the overlay is never shown, nothing is spoken or posted.
@MainActor @Suite struct VoiceApprovalTests {
    final class FakeVoice: AnnouncementVoice {
        var lines: [String] = []
        var done: [(Bool) -> Void] = []
        var stops = 0
        func announce(_ text: String, done: @escaping (Bool) -> Void) { lines.append(text); self.done.append(done) }
        func stop() {
            stops += 1
            let d = done
            done = []
            d.forEach { $0(false) }
        }
        func finish() { done.removeFirst()(true) }
    }

    final class Box<T> { var value: T; init(_ v: T) { value = v } }

    func session(voiceApprovals: Bool = true) -> (ClientSession, FakeVoice, Box<[Envelope]>, Box<Double>) {
        var cfg = SessionConfig()
        cfg.inputTap = false
        cfg.captureEnabled = false
        cfg.voiceApprovals = voiceApprovals
        let s = ClientSession(config: cfg, overlay: OverlayController())
        s.wireConfirmations()
        let voice = FakeVoice()
        s.announcer = voice
        let sent = Box<[Envelope]>([])
        s.connection.sentTap = { sent.value.append($0) }
        let t = Box(100.0)
        s.overlay?.model.clock = { t.value }
        return (s, voice, sent, t)
    }

    func event<T: Encodable>(_ type: String, _ payload: T) throws -> Envelope {
        Envelope(type: type, ts: 0, data: try JSONValue.from(payload))
    }

    func request(_ s: ClientSession, id: String = "c1", summary: String) throws {
        let r = ConfirmRequest(confirmID: id, cmdID: "k1", summary: summary, countdown: 10)
        s.handle(try event(EventType.confirmRequest, r))
    }

    func announced(_ sent: Box<[Envelope]>) -> [ConfirmAnnounced] {
        sent.value.filter { $0.type == EventType.confirmAnnounced }.compactMap { try? $0.payload(ConfirmAnnounced.self) }
    }

    @Test func theLineIsSaidFromTheBrainsSummaryOnly() {
        let summary = #"press return (the focused element is text area "Message", where Return may send)"#
        #expect(ClientSession.announcement(summary) == "Freefall needs your OK: \(summary). Say yes or no.")
        let long = ClientSession.announcement("type " + String(repeating: "a", count: 500))
        #expect(long.count < 400 && long.hasSuffix("and more on the screen. Say yes or no."))
        #expect(!ClientSession.announcement("type \"a\nb\"").contains("\n"))
    }

    @Test func confirmAnnouncedGoesOnlyOnceTheLineWasSaid() throws {
        let (s, voice, sent, t) = session()
        try request(s, summary: "press return (send)")
        #expect(voice.lines == ["Freefall needs your OK: press return (send). Say yes or no."])
        #expect(s.announcing?.id == "c1" && announced(sent).isEmpty)
        // The countdown waits while it is said: 30 s later 10 s are still left.
        t.value = 130
        #expect(s.overlay?.model.confirm?.remaining(at: t.value) == 10)
        voice.finish()
        let a = try #require(announced(sent).first)
        #expect(a.confirm_id == "c1" && a.remaining_s == 10)
        #expect(s.announcing == nil)
    }

    @Test func aStoppedOrClosedAnnouncementTellsTheBrainNothing() throws {
        let (s, voice, sent, _) = session()
        try request(s, summary: "press return")
        s.escapePressed()  // Esc stops the voice
        #expect(voice.stops == 1 && announced(sent).isEmpty && s.announcing == nil)
        // The pill closes while it is said (a click on Cancel): stopped, nothing sent.
        try request(s, id: "c2", summary: "press return")
        s.overlay?.model.answerConfirm(false)
        #expect(voice.stops == 2 && announced(sent).isEmpty)
        #expect(sent.value.contains { $0.type == EventType.confirmReply })
    }

    @Test func withoutVoiceApprovalsNothingIsSaid() throws {
        let (s, voice, sent, _) = session(voiceApprovals: false)
        try request(s, summary: "press return")
        #expect(voice.lines.isEmpty && announced(sent).isEmpty && s.overlay?.model.confirm != nil)
    }

    @Test func aRefusedYesIsSaidAndTheLineAnnouncedAgain() throws {
        let (s, voice, sent, _) = session()
        try request(s, summary: "press return")
        voice.finish()
        #expect(announced(sent).count == 1)
        s.handle(try event(EventType.error, ErrorEvent(code: "voice_answer", message: "Not counted, say it again after the question.")))
        #expect(s.overlay?.model.confirm != nil)  // the pill stays
        #expect(voice.lines.last == "Not counted, say it again after the question.")
        #expect(announced(sent).count == 1)
        voice.finish()
        #expect(announced(sent).count == 2)
    }

    @Test func aVoiceApprovalForAPillThisClientDeclinedStopsEverything() throws {
        let (s, voice, _, _) = session()
        try request(s, summary: "press return")
        voice.finish()
        s.overlay?.model.answerConfirm(false)  // the countdown ran out, or Cancel
        s.handle(try event(EventType.confirmResolved, ConfirmResolved(confirmID: "c1", approved: true)))
        #expect(s.stopped)
        // A voice answer for the pill still showing just closes it.
        let (s2, voice2, _, _) = session()
        try request(s2, summary: "press return")
        voice2.finish()
        s2.handle(try event(EventType.confirmResolved, ConfirmResolved(confirmID: "c1", approved: true)))
        #expect(!s2.stopped && s2.overlay?.model.confirm == nil)
    }
}
