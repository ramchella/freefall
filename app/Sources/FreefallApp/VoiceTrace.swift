import Foundation
import FreefallCore

/// Called on the app's main queue. File work stays off the microphone and UI threads.
final class VoiceTrace {
    let url: URL
    private let writer = DispatchQueue(label: "ai.freefall.voice-trace")
    private var sampleStart: TimeInterval?
    private var peak = 0.0
    private var samples = 0
    var enabled = false {
        didSet {
            guard enabled != oldValue else { return }
            if oldValue && !enabled { append("logging_disabled", [:]) }
            resetLevels()
            if enabled { record("logging_enabled", ["bundle": Bundle.main.bundleIdentifier ?? "unknown"]) }
        }
    }

    init(url: URL? = nil) {
        let folder = Bundle.main.bundleIdentifier == "ai.freefall.app.development" ? "Freefall Development" : "Freefall"
        self.url = url ?? FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/\(folder)/voice.jsonl")
    }

    func resetLevels() {
        sampleStart = nil
        peak = 0
        samples = 0
    }

    func level(_ level: Double, now: TimeInterval) {
        guard enabled else { return }
        if sampleStart == nil { sampleStart = now }
        samples += 1
        peak = max(peak, level)
        guard now - (sampleStart ?? now) >= 2 else { return }
        // AudioLevel maps -50...0 dBFS onto 0...1, clamping quieter input.
        record("microphone_level", ["peak_dbfs_floor_minus_50": String(Int((50 * peak - 50).rounded())),
                                     "callbacks": String(samples)])
        resetLevels()
    }

    /// The brain session this trace belongs to (set on connect), so client
    /// and brain traces join on `sid`.
    var session: String?

    func record(_ event: String, _ fields: [String: String] = [:]) {
        if enabled { append(event, fields) }
    }

    private func append(_ event: String, _ fields: [String: String]) {
        let date = Date()
        // Monotonic seconds (mach uptime): the same clock as the brain's
        // time.monotonic and the e2e observer, so traces line up exactly.
        let mono = String(format: "%.4f", ProcessInfo.processInfo.systemUptime)
        let sid = session
        let file = url
        writer.async {
            let fm = FileManager.default
            do {
                let dir = file.deletingLastPathComponent()
                try fm.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                let size = (try? fm.attributesOfItem(atPath: file.path)[.size] as? NSNumber)?.intValue
                if size == nil || (size ?? 0) >= 1_048_576 { BrainLogs.rotate(file, keep: 1) }
                var line = fields
                let formatter = ISO8601DateFormatter()
                formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
                line["time"] = formatter.string(from: date)
                line["event"] = event
                line["m"] = mono
                if let sid, line["sid"] == nil { line["sid"] = sid }
                var data = try JSONEncoder().encode(line)
                data.append(0x0a)
                let handle = try FileHandle(forWritingTo: file)
                defer { try? handle.close() }
                try handle.seekToEnd()
                try handle.write(contentsOf: data)
            } catch { NSLog("Freefall: could not write voice diagnostics (%ld)", (error as NSError).code) }
        }
    }
}
