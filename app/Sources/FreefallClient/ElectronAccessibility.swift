import AppKit
import ApplicationServices

/// Electron apps (ClickUp, Slack, Notion, VS Code, ...) build their
/// accessibility tree only when an assistive app asks for it: until then the
/// focused element is unknown to Freefall, so every dictated sentence asked
/// for approval. Setting the app element's `AXManualAccessibility` to true
/// turns the tree on (Electron's documented switch for assistive apps).
///
/// Only Electron apps get it, and only that attribute: Chromium browsers
/// answer `AXEnhancedUserInterface` instead, which also changes window
/// animations, so it is never set. Cheap (a file check and one attribute
/// write per process, cached by pid and launch date) and fail-soft: a write
/// the app refuses is tried again on a later read, a few times at most.
public enum ElectronAccessibility {
    static let attribute = "AXManualAccessibility"
    static let maxAttempts = 3

    /// An app bundle that embeds Electron: `Contents/Frameworks/Electron
    /// Framework.framework` is there.
    public static func isElectron(bundleURL: URL?) -> Bool {
        guard let url = bundleURL else { return false }
        let framework = url.appendingPathComponent("Contents/Frameworks/Electron Framework.framework", isDirectory: true)
        var dir: ObjCBool = false
        return FileManager.default.fileExists(atPath: framework.path, isDirectory: &dir) && dir.boolValue
    }

    struct Key: Hashable {
        let pid: pid_t
        let launched: Double?
    }

    enum Entry { case notElectron, enabled, failed(Int) }

    private static let lock = NSLock()
    nonisolated(unsafe) private static var seen: [Key: Entry] = [:]

    /// Turn on the accessibility tree of `app` if it is an Electron app, once
    /// per process. Call it before reading its AX tree or focus, off the
    /// main thread (the write is an AX call into the app).
    public static func enable(for app: NSRunningApplication?) {
        guard let app else { return }
        let pid = app.processIdentifier
        guard pid > 0, pid != ProcessInfo.processInfo.processIdentifier else { return }
        // Through the secure-field mask's ledger (review): it records the processes it
        // switched on and turns the flag back off when the session ends, the app
        // quits or after a crash. A write of our own here would bypass that record,
        // and the mask would then see the flag as the app's own and leave it on.
        SecureFieldMask.enableManualAccessibility(pid: pid)
    }

    /// Whether to write the attribute for `key` now: not for a process
    /// already done, known not to be Electron, or out of attempts.
    static func claim(_ key: Key, isElectron: () -> Bool) -> Bool {
        lock.lock()
        let entry = seen[key]
        lock.unlock()
        switch entry {
        case .notElectron?, .enabled?: return false
        case .failed(let n)? where n >= maxAttempts: return false
        case .failed?: return true
        case nil:
            let electron = isElectron()
            lock.lock()
            if seen[key] == nil { seen[key] = electron ? .failed(0) : .notElectron }
            if seen.count > 512 { seen = seen.filter { k, _ in k == key } }  // a long session: forget old processes
            lock.unlock()
            return electron
        }
    }

    static func record(_ key: Key, ok: Bool) {
        lock.lock()
        defer { lock.unlock() }
        if ok {
            seen[key] = .enabled
        } else if case .failed(let n)? = seen[key] {
            seen[key] = .failed(n + 1)
        }
    }

    static func reset() {
        lock.lock()
        seen = [:]
        lock.unlock()
    }
}
