import AVFoundation
import Foundation
import Testing
@testable import FreefallClient

/// Spoken replies: the on-device voice renders real audio for a `say` line.
/// Rendered to buffers with AVSpeechSynthesizer.write, never played.
/// FREEFALL_REPLY_WAV=<path> also writes the audio to a WAV there, so a
/// speech-to-text check can compare it with the reply text (README: Voice that stays on your Mac).
@Suite struct SpokenReplyTests {
    static let reply = "I typed hello"

    /// Buffers seen so far, shared between the synthesizer's callback and the watchdog.
    private final class Render: @unchecked Sendable {
        let lock = NSLock()
        var frames = 0, rate = 0.0
        var peak: Float = 0
        var file: AVAudioFile?
        var lastBuffer: Date?
        private var done: CheckedContinuation<Void, Never>?

        init(_ done: CheckedContinuation<Void, Never>) { self.done = done }

        /// Resumes the render once, whoever notices the end first.
        func finish() {
            lock.lock()
            let c = done
            done = nil
            lock.unlock()
            c?.resume()
        }

        var finished: Bool { lock.lock(); defer { lock.unlock() }; return done == nil }
    }

    /// Ends a render with no closing buffer: some macOS releases (27.3,
    /// public #2576) deliver the audio but never the empty buffer that marks
    /// the end. Quiet this long after the last buffer counts as the end.
    static let renderIdle: TimeInterval = 0.5
    /// A synthesizer that never produces audio fails the test, not hangs the suite.
    static let renderLimit: TimeInterval = 15

    /// Renders `u` and returns (frames, sample rate, peak 0...1).
    static func render(_ u: AVSpeechUtterance, to path: String?) async -> (frames: Int, rate: Double, peak: Float) {
        let synth = AVSpeechSynthesizer()
        var state: Render!
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            let r = Render(done)
            state = r
            synth.write(u) { buffer in
                guard !r.finished else { return }
                guard let pcm = buffer as? AVAudioPCMBuffer, pcm.frameLength > 0 else {
                    r.finish()  // an empty buffer marks the end
                    return
                }
                r.lock.lock()
                defer { r.lock.unlock() }
                r.lastBuffer = Date()
                r.frames += Int(pcm.frameLength)
                r.rate = pcm.format.sampleRate
                if let ch = pcm.floatChannelData?[0] {
                    for i in 0..<Int(pcm.frameLength) { r.peak = max(r.peak, abs(ch[i])) }
                } else if let ch = pcm.int16ChannelData?[0] {
                    for i in 0..<Int(pcm.frameLength) { r.peak = max(r.peak, abs(Float(ch[i]) / 32768)) }
                }
                if let path {
                    if r.file == nil {
                        r.file = try? AVAudioFile(forWriting: URL(fileURLWithPath: path), settings: pcm.format.settings,
                                                  commonFormat: pcm.format.commonFormat, interleaved: pcm.format.isInterleaved)
                    }
                    try? r.file?.write(from: pcm)
                }
            }
            let started = Date()
            Task.detached {
                while !r.finished {
                    try? await Task.sleep(nanoseconds: 100_000_000)
                    r.lock.lock()
                    let last = r.lastBuffer
                    r.lock.unlock()
                    let idle = last.map { Date().timeIntervalSince($0) >= renderIdle } ?? false
                    if idle || Date().timeIntervalSince(started) >= renderLimit { r.finish() }
                }
            }
        }
        withExtendedLifetime(synth) {}
        state.lock.lock()
        defer { state.lock.unlock() }
        state.file = nil  // close the WAV before anyone reads it
        return (state.frames, state.rate, state.peak)
    }

    @Test func onDeviceVoiceRendersTheReply() async throws {
        let speech = SystemSpeech()
        #expect(speech.utterance("   ") == nil)  // a blank line is never spoken
        let u = try #require(speech.utterance("  \(Self.reply)\n"))
        #expect(u.speechString == Self.reply)
        let out = ProcessInfo.processInfo.environment["FREEFALL_REPLY_WAV"]
        let r = await Self.render(u, to: out)
        #expect(r.rate > 0)
        let seconds = Double(r.frames) / r.rate
        // Three words at normal speed: well under a second is silence or a
        // stub, several seconds a stuck voice.
        #expect(seconds > 0.4 && seconds < 5, "rendered \(seconds) s")
        #expect(r.peak > 0.05, "peak \(r.peak): the audio is not silent")
    }
}
