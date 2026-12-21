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

    static let chineseReply = "好的，我现在打开邮件，给小明写信。"
    static var hasChineseVoice: Bool { SystemSpeech.installedVoice(language: "zh-CN") != nil }

    /// Default voice: a line in another script than the Mac's gets a voice of
    /// its own language; a line in the Mac's language keeps the system voice.
    @Test(.enabled(if: hasChineseVoice)) func defaultVoiceFollowsTheReplysLanguage() {
        let zh = SystemSpeech.voice(for: Self.chineseReply, system: "en-US")
        #expect(zh.map { SystemSpeech.primaryLanguage($0.language) } == "zh")
        #expect(SystemSpeech.voice(for: "好的，打开 Mail。", system: "en-US") != nil)  // mostly Chinese
        #expect(SystemSpeech.voice(for: Self.reply + " and sent it to Sam", system: "en-US") == nil)
        #expect(SystemSpeech.voice(for: Self.chineseReply, system: "zh-Hans-CN") == nil)  // already a Chinese Mac
        #expect(SystemSpeech.voice(for: "ok", system: "en-US") == nil)  // too short to tell: the system voice
    }

    /// A voice the user picked is kept, whatever the line's language.
    @Test func aChosenVoiceIsNeverReplaced() throws {
        let chosen = try #require(AVSpeechSynthesisVoice.speechVoices().first { $0.language.hasPrefix("en") })
        let u = try #require(SystemSpeech(voice: chosen.identifier).utterance(Self.chineseReply))
        #expect(u.voice?.identifier == chosen.identifier)
    }

    /// The bug this fixes: with Default on a Mac set to English, a Chinese
    /// reply rendered as almost no audio.
    @Test(.enabled(if: hasChineseVoice)) func aChineseReplyIsSpokenWithTheDefaultVoice() async throws {
        let u = try #require(SystemSpeech().utterance(Self.chineseReply))
        let r = await Self.render(u, to: nil)
        let seconds = Double(r.frames) / max(r.rate, 1)
        #expect(seconds > 1.5, "rendered \(seconds) s")
        #expect(r.peak > 0.05)
    }

    /// Short confirmations: the recognizer splits them between Simplified and
    /// Traditional Chinese, under 0.6 each (reported in #2344).
    @Test(.enabled(if: hasChineseVoice), arguments: ["好的", "已完成", "文件已保存。"])
    func aShortChineseConfirmationIsSpoken(_ line: String) async throws {
        let u = try #require(SystemSpeech().utterance(line))
        #expect(u.voice.map { SystemSpeech.primaryLanguage($0.language) } == "zh")
        let r = await Self.render(u, to: nil)
        #expect(r.peak > 0.05, "\(line): peak \(r.peak)")
    }

    /// #2347 review: on a Mac set to Russian the recognizer calls these Bulgarian
    /// (0.937, 0.905, 0.998), and with a Bulgarian voice installed they were read
    /// by it, though main read them with the Russian system voice. A line in the
    /// Mac's script keeps the system voice, whatever voices are installed.
    @Test(arguments: ["Готово.", "Да.", "Да, готово."])
    func aShortLineInTheMacsScriptKeepsTheSystemVoice(_ line: String) {
        #expect(SystemSpeech.language(for: line, system: "ru-RU") == nil)
    }

    /// The cases the review confirmed still change the voice: a line in another
    /// script than the Mac's gets a voice of its own language.
    @Test func aLineInAnotherScriptStillGetsItsOwnVoice() {
        #expect(SystemSpeech.language(for: "Открываю почту и создаю черновик.", system: "en-US") == "ru")
        // Short and mixed: pin only that it leaves the English voice for a Cyrillic one.
        #expect(SystemSpeech.language(for: "Хорошо, открываю Mail.", system: "en-US").flatMap(SystemSpeech.script) == "Cyrl")
        #expect(SystemSpeech.language(for: "I opened Mail and wrote a draft to Sam.", system: "ru-RU") == "en")
        #expect(SystemSpeech.language(for: Self.chineseReply, system: "en-US").map(SystemSpeech.primaryLanguage) == "zh")
        #expect(SystemSpeech.language(for: Self.chineseReply, system: "ru-RU").map(SystemSpeech.primaryLanguage) == "zh")
    }

    @Test func theScriptOfALanguage() {
        #expect(SystemSpeech.script("ru-RU") == "Cyrl")
        #expect(SystemSpeech.script("bg") == "Cyrl")
        #expect(SystemSpeech.script("uk") == "Cyrl")
        #expect(SystemSpeech.script("en-US") == "Latn")
        #expect(SystemSpeech.script("zh-CN") == "Hans")
        #expect(SystemSpeech.script("zh-Hans-CN") == "Hans")
        #expect(SystemSpeech.script("ja") == "Jpan")
    }
}
