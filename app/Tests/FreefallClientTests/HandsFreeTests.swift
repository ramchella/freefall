import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Hands-free listening on this Mac: the switch is hidden with a brain that
/// does not know it, an older brain is never sent the event, and Freefall's
/// own voice never goes to the brain with the open microphone.
@Suite struct HandsFreeTests {
    final class Box<T> { var value: T; init(_ v: T) { value = v } }

    @Test func theSwitchShowsOnlyWithABrainThatKnowsIt() {
        #expect(!HandsFree.shown(brainSupports: nil, on: false))
        #expect(!HandsFree.shown(brainSupports: false, on: false))
        #expect(HandsFree.shown(brainSupports: true, on: false))
        #expect(HandsFree.shown(brainSupports: false, on: true))  // can always be turned off
        #expect(HandsFree.micOpen(wanted: true, brainSupports: true, live: false))
        #expect(!HandsFree.micOpen(wanted: true, brainSupports: nil, live: false))
        #expect(!HandsFree.micOpen(wanted: true, brainSupports: true, live: true))
        #expect(!HandsFree.micOpen(wanted: false, brainSupports: true, live: false))
    }

    @Test func theEchoGateHoldsWhileSpeakingAndForTheTail() {
        var g = EchoGate()
        #expect(g.admit(speaking: false, now: 0) == (true, false))
        #expect(g.admit(speaking: true, now: 1) == (false, true))
        #expect(g.admit(speaking: true, now: 2) == (false, false))
        #expect(g.admit(speaking: false, now: 3) == (false, true))
        #expect(g.admit(speaking: false, now: 3 + EchoGate.tail - 0.01) == (false, false))
        #expect(g.admit(speaking: false, now: 3 + EchoGate.tail + 0.01) == (true, false))
    }

    func session() -> (ClientSession, Box<[Envelope]>) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg)
        let sent = Box<[Envelope]>([])
        s.connection.sentTap = { sent.value.append($0) }
        return (s, sent)
    }

    func created(handsfree: Bool?) -> Envelope {
        var data: [String: JSONValue] = ["session": "s_fake", "brain": "freefall/0.2"]
        if let handsfree { data["handsfree"] = .bool(handsfree) }
        return Envelope(type: EventType.sessionCreated, ts: 0, data: .object(data))
    }

    @Test func anOlderBrainIsNeverSentHandsFree() {
        let (s, sent) = session()
        s.handle(created(handsfree: nil))
        s.setHandsFree(true)
        #expect(!sent.value.contains { $0.type == EventType.handsFreeSet })
        #expect(!s.handsFreeOn)
    }

    @Test func freefallsOwnVoiceIsNotSentAndTheBrainHearsItSpeaks() throws {
        let (s, sent) = session()
        s.handle(created(handsfree: true))
        let voice = FakeSpeech()
        s.speaker = voice
        s.setHandsFree(true)
        let set = try #require(sent.value.last { $0.type == EventType.handsFreeSet })
        #expect(set.data["on"] == .bool(true))
        let chunk = PCMChunker.littleEndian([100, -100, 200])
        s.sendAudio(chunk, seq: 1)
        #expect(s.connection.sentFrames == 1)
        voice.isSpeaking = true
        s.sendAudio(chunk, seq: 2)
        s.sendAudio(chunk, seq: 3)
        #expect(s.connection.sentFrames == 1)  // its own voice: dropped here
        s.publishState(force: true, pollFocus: false)
        let state = try #require(sent.value.last { $0.type == EventType.clientState })
        #expect(state.data["speaking"] == .bool(true))
        // Refused by the brain (or Live took over): the gate is off again.
        s.handle(Envelope(type: EventType.handsFreeState, ts: 0, data: ["on": .bool(false), "error": .string("no")]))
        #expect(!s.handsFreeOn)
        s.sendAudio(chunk, seq: 4)
        #expect(s.connection.sentFrames == 2)
    }
}
