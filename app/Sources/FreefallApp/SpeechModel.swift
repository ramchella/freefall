import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// The on-device speech models: asks the brain's `speech-model` command to
/// check, download or remove them, one at a time, and follows its output.
/// The states live in `SpeechInstall` (FreefallCore), which is tested.
/// Used by Settings > Voice and by the Voice step of onboarding.
final class SpeechModels: ObservableObject {
    @Published private(set) var flow = SpeechInstall()
    @Published var available = true
    @Published var needsRuntime = false  // this brain has no local-stt extra: nothing to download into
    /// Rows can appear before the status command releases the tool for Download or Remove.
    @Published private(set) var checkingStatus = false
    @Published private(set) var removing: String?  // the model being removed
    @Published private(set) var removalErrors: [String: String] = [:]  // why the last remove failed, by model
    private var process: Process?
    /// The brain's command line for `speech-model ...`; a fake tool in tests.
    var tool: ([String]) throws -> (executable: String, arguments: [String]) = {
        let c = try BrainProcess.tool($0)
        return (c.executable, c.arguments)
    }

    init(preview: SpeechInstall? = nil) {
        if let preview { flow = preview }
    }

    func state(_ id: String) -> SpeechModelState { flow.state(id) }
    /// The model being downloaded or removed.
    var working: String? { flow.working ?? removing }

    func refresh() {
        guard process == nil else { return }
        checkingStatus = true
        needsRuntime = false
        run(["status"]) { [weak self] line in
            if line == "unavailable" { self?.available = false }
            if line == "needs-runtime" { self?.needsRuntime = true }
            if LocalSpeechModel.status(line: line) != nil { self?.available = true; self?.flow.status(line: line) }
        } end: { [weak self] _ in self?.checkingStatus = false }
    }

    /// Downloads one model (only when the user picked it); `done` gets it once ready.
    /// Returns whether the download started (a missing tool ends it at once).
    @discardableResult
    func install(_ id: String, then done: @escaping () -> Void) -> Bool {
        guard process == nil, flow.begin(id) else { return false }
        removalErrors[id] = nil
        run(["install", id]) { [weak self] line in
            self?.flow.install(line: line)
        } end: { [weak self] _ in
            if self?.flow.ended() == id { done() }
        }
        return flow.working == id
    }

    /// `done` gets whether the files are gone, so a selection is cleared only then.
    func remove(_ id: String, then done: @escaping (Bool) -> Void = { _ in }) {
        guard process == nil, working == nil else { return done(false) }
        removing = id
        removalErrors[id] = nil
        var output: [String] = []
        run(["remove", id]) { output.append($0) } end: { [weak self] ok in
            self?.removing = nil
            if let why = SpeechModelState.removalError(succeeded: ok, output: output) {
                // Files may remain: show why, and re-read what is really on disk.
                self?.removalErrors[id] = why
                self?.refresh()
                done(false)
            } else {
                self?.flow.removed(id)
                done(true)
            }
        }
    }

    func cancel() {
        process?.terminate()
        process = nil
        removing = nil
        checkingStatus = false
        flow.cancel()
    }

    /// Runs the tool off the main thread; `line` and `end` come on it, and
    /// not at all once cancelled.
    private func run(_ action: [String], line: @escaping (String) -> Void, end: @escaping (Bool) -> Void) {
        guard process == nil else { return }
        guard let cmd = try? tool(["speech-model"] + action) else {
            available = false
            return end(false)
        }
        let p = Process(), out = Pipe()
        p.executableURL = URL(fileURLWithPath: cmd.executable)
        p.arguments = cmd.arguments
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice
        // Launch here, on the main thread, before `process` is set: `cancel()`
        // (also on main) then only ever terminates a launched process.
        // Terminating one not yet launched raises and crashes the app.
        guard (try? p.run()) != nil else { return end(false) }
        process = p
        func onMain(_ f: @escaping () -> Void) {
            DispatchQueue.main.async { [weak self] in if self?.process === p { f() } }
        }
        DispatchQueue.global().async {
            var buffer = Data()
            while case let d = out.fileHandleForReading.availableData, !d.isEmpty {
                buffer.append(d)
                while let nl = buffer.firstIndex(of: 10) {
                    let text = String(decoding: buffer[..<nl], as: UTF8.self)
                    buffer.removeSubrange(...nl)
                    onMain { line(text) }
                }
            }
            p.waitUntilExit()
            let ok = p.terminationStatus == 0
            onMain { [weak self] in
                self?.process = nil
                end(ok)
            }
        }
    }
}

/// Settings > Voice: who turns speech into text.
struct SpeechRecognitionSection: View {
    @ObservedObject var state: AppState
    @ObservedObject var models: SpeechModels  // owned by SettingsView, so it outlives a pane switch

    var body: some View {
        Section(header: FormHeader("Speech recognition")) {
            Picker("Understand speech with", selection: $state.speechModel) {
                Text("Cloud").tag("")
                ForEach(LocalSpeechModel.all.filter { models.state($0.id) == .ready || $0.id == state.speechModel }) {
                    Text($0.name + " (on this Mac)").tag($0.id)
                }
            }
            Text(note).font(T.callout).foregroundStyle(P.ink2)
        }
        .onAppear { models.refresh() }
        Section(header: FormHeader("Models on this Mac")) {
            if models.available {
                if models.needsRuntime {
                    Text("On-device speech is not part of this brain. Freefall.dmg includes it; for a source install with Python 3.12 or 3.13, run in the Freefall folder: make app")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
                ForEach(LocalSpeechModel.all) { row($0) }
                    .disabled(models.checkingStatus)
            } else {
                Text("On-device speech needs Python 3.12 or 3.13. Install Python 3.13, delete the .venv folder in the Freefall folder, then run: make app")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    func row(_ m: LocalSpeechModel) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                Text(m.name)
                Text(m.size).font(T.caption).foregroundStyle(P.ink3)
                Spacer()
                switch models.state(m.id) {
                case .checking, .unavailable: ProgressView().controlSize(.small)
                case .missing, .failed:
                    Button("Download") { state.downloadSpeechModel(m.id, using: models) }
                        .disabled(models.working != nil || models.needsRuntime)
                case .downloading(let p):
                    ProgressView(value: p).frame(width: 110)
                    Text("\(Int(p * 100)) %").font(T.mono.monospacedDigit()).foregroundStyle(P.ink2)
                    Button("Cancel") { models.cancel() }
                case .ready:
                    if state.speechModel == m.id { Text("In use").font(T.caption).foregroundStyle(P.landed) }
                    Button("Remove") {
                        models.remove(m.id) { removed in
                            if removed, state.speechModel == m.id { state.speechModel = "" }
                        }
                    }
                    .disabled(models.working != nil)
                }
            }
            Text(m.note).font(T.callout).foregroundStyle(P.ink2)
            if case .failed(let why) = models.state(m.id) { Text(why).font(T.callout).foregroundStyle(.red) }
            if let why = models.removalErrors[m.id] { Text(why).font(T.callout).foregroundStyle(.red) }
        }
    }

    var note: String {
        state.speechModel.isEmpty
            ? "Your voice goes to a cloud service. Download a model below (from Hugging Face) to transcribe on this Mac instead, with no key."
            : "Used for the talk keys. Your voice stays on this Mac; the text of what you say still goes to your model. Live mode stays off while a model here is in use, because it streams your voice to its model."
    }
}
