import Foundation
import FreefallCore
import Testing
@testable import FreefallApp

/// The installer onboarding and Settings share, driven by a fake
/// `speech-model` tool that prints fixed lines. No brain, no model, no download.
@MainActor
@Suite(.serialized) struct SpeechModelsTests {
    let dir: URL

    init() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("ffspeech-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    /// A tool that answers `speech-model status|install <id>` with `script`.
    func models(_ script: String) throws -> SpeechModels {
        let tool = dir.appendingPathComponent("tool").path
        try ("#!/bin/sh\n" + script + "\n").write(toFile: tool, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool)
        let m = SpeechModels()
        m.tool = { (tool, $0) }
        return m
    }

    func wait(_ m: SpeechModels, until done: @escaping () -> Bool) async {
        for _ in 0..<500 where !done() { try? await Task.sleep(nanoseconds: 20_000_000) }
    }

    @Test func installReportsProgressAndHandsBackTheReadyModel() async throws {
        let m = try models("""
        case "$2" in
          status) echo "parakeet:v3 missing"; echo "whisper:small ready";;
          install) echo "progress 0.5"; sleep 0.2; echo "progress 1"; echo ready;;
        esac
        """)
        m.refresh()
        #expect(m.checkingStatus)
        await wait(m) { !m.checkingStatus }
        #expect(m.state("whisper:small") == .ready)
        #expect(m.state("parakeet:v3") == .missing)
        var picked: String?
        m.install("parakeet:v3") { picked = "parakeet:v3" }
        #expect(m.working == "parakeet:v3")
        await wait(m) { picked != nil }
        #expect(picked == "parakeet:v3")
        #expect(m.state("parakeet:v3") == .ready)
        #expect(m.working == nil)
    }

    @Test func aCachedRowWaitsForTheStatusCommandBeforeRemoval() async throws {
        let m = try models("""
        case "$2" in
          status) echo "whisper:small ready";;
          remove) echo missing;;
        esac
        """)
        m.refresh()
        await wait(m) { !m.checkingStatus }
        #expect(m.state("whisper:small") == .ready)

        m.refresh()
        // The cached row is ready, but the status command still owns the tool.
        #expect(m.state("whisper:small") == .ready)
        #expect(m.checkingStatus)
        await wait(m) { !m.checkingStatus }
        m.remove("whisper:small")
        #expect(m.removing == "whisper:small")
        await wait(m) { m.working == nil }
        #expect(m.state("whisper:small") == .missing)
    }

    @Test func aFailedRemovalReportsThatTheModelStayed() async throws {
        let m = try models("""
        case "$2" in
          status) echo "whisper:small ready";;
          remove) exit 1;;
        esac
        """)
        m.refresh()
        await wait(m) { !m.checkingStatus }
        var removed: Bool?
        m.remove("whisper:small") { removed = $0 }
        await wait(m) { removed != nil }
        #expect(removed == false)
        #expect(m.removalErrors["whisper:small"] != nil)
    }

    @Test func anUnavailableToolDoesNotLeaveStatusChecking() {
        let m = SpeechModels()
        m.tool = { _ in throw CocoaError(.fileNoSuchFile) }
        m.refresh()
        #expect(!m.available)
        #expect(!m.checkingStatus)
    }

    @Test func aRejectedHashIsShownAndNothingIsSelected() async throws {
        let m = try models(#"echo "progress 0.9"; echo "error The downloaded file vocab.txt is not the expected one. Try again."; exit 1"#)
        var picked = false
        m.install("whisper:small") { picked = true }
        await wait(m) { m.working == nil }
        #expect(!picked)
        #expect(m.state("whisper:small") == .failed("The downloaded file vocab.txt is not the expected one. Try again."))
    }

    @Test func cancelStopsTheToolAndTheModelIsMissing() async throws {
        let m = try models(#"echo "progress 0.1"; exec sleep 30"#)
        var picked = false
        m.install("whisper:turbo") { picked = true }
        await wait(m) { m.state("whisper:turbo") == .downloading(0.1) }
        m.cancel()
        #expect(m.working == nil)
        #expect(m.state("whisper:turbo") == .missing)
        try? await Task.sleep(nanoseconds: 200_000_000)
        #expect(!picked)
        #expect(m.state("whisper:turbo") == .missing)
    }

    /// Cancel straight after Download, before the tool has printed anything,
    /// used to terminate a process not yet launched and crash the app (upstream #1943).
    @Test func cancelRightAfterInstallDoesNotCrashAndAllowsARetry() async throws {
        let m = try models("""
        if [ "$3" = "parakeet:v3" ]; then
            sleep 1
            touch "$0.completed"
        fi
        echo ready
        """)
        var picked: [String] = []
        m.install("parakeet:v3") { picked.append("parakeet:v3") }
        m.cancel()
        #expect(m.working == nil)
        m.install("whisper:small") { picked.append("whisper:small") }
        await wait(m) { m.working == nil }
        #expect(picked == ["whisper:small"])
        #expect(m.state("parakeet:v3") == .missing)
        #expect(m.state("whisper:small") == .ready)
        try await Task.sleep(nanoseconds: 1_200_000_000)
        #expect(!FileManager.default.fileExists(atPath: dir.appendingPathComponent("tool.completed").path))
    }

    /// Picking Cloud during a download keeps Cloud; the model is only made
    /// available (upstream #1938).
    @Test func aFinishingDownloadDoesNotOverwriteALaterVoiceChoice() async throws {
        let state = onboardingState()
        let m = try models("sleep 0.3; echo ready")
        state.speechModel = "whisper:small"
        state.downloadSpeechModel("parakeet:v3", using: m)
        state.speechModel = ""  // the user picks Cloud before the tool finishes
        await wait(m) { m.working == nil }
        #expect(m.state("parakeet:v3") == .ready)
        #expect(state.speechModel.isEmpty)
    }

    @Test func aFinishingDownloadIsSelectedWhenNothingElseWasChosen() async throws {
        let state = onboardingState()
        let m = try models("echo ready")
        state.speechModel = ""
        state.downloadSpeechModel("parakeet:v3", using: m)
        await wait(m) { m.working == nil }
        #expect(state.speechModel == "parakeet:v3")
    }

    @Test func anInstallerWithoutItsToolLeavesThePendingChoice() async throws {
        let state = onboardingState()
        let first = try models("sleep 0.3; echo ready")
        let unavailable = SpeechModels()
        unavailable.tool = { _ in throw CocoaError(.fileNoSuchFile) }
        state.downloadSpeechModel("whisper:small", using: first)
        state.downloadSpeechModel("parakeet:v3", using: unavailable)
        await wait(first) { first.working == nil }
        #expect(state.speechModel == "whisper:small")
    }
}
