import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private final class HandsFreeMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    private(set) var starts = 0
    private(set) var stops = 0
    func start() throws { starts += 1 }
    func stop() { stops += 1 }
}

@MainActor
private func handsFreeState(_ mic: HandsFreeMic, suite: String) -> AppState {
    KeychainStore.service = "ai.freefall.handsfree-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.speechModel = "parakeet:v3"
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
    s.startAudioWatch = { _ in { } }
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    return s
}

/// Hands-free is off by default and remembered; the microphone opens only on
/// the brain's yes and closes when it is turned off; the talk shortcut does
/// not open a second capture.
@MainActor @Test func handsFreeOpensTheMicOnlyOnTheBrainsYesAndIsRemembered() {
    let suite = "ai.freefall.app.handsfree-tests"
    let mic = HandsFreeMic()
    let state = handsFreeState(mic, suite: suite)
    #expect(!state.handsFree && !state.handsFreeMic)
    state.brainHandsFree = true
    state.setHandsFree(true)
    #expect(state.handsFree && mic.starts == 0)  // asked; nothing heard yet
    #expect(UserDefaults(suiteName: suite)!.bool(forKey: HandsFree.defaultsKey))
    state.openHandsFreeMic()  // what handsfree.state on does
    #expect(state.handsFreeMic && mic.starts == 1 && state.menuBarActivity.microphoneOpen)
    state.startListening()  // the talk shortcut: the mic is already open
    #expect(mic.starts == 1 && !state.listening)
    state.setHandsFree(false)
    #expect(!state.handsFree && !state.handsFreeMic && mic.stops == 1)
    #expect(!UserDefaults(suiteName: suite)!.bool(forKey: HandsFree.defaultsKey))
}
