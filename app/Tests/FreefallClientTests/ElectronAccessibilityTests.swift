import AppKit
import Foundation
import Testing
@testable import FreefallClient

/// Electron apps (ClickUp) report their focused text input only once
/// `AXManualAccessibility` is set: detection by the embedded framework, and
/// one write per process.
@Suite(.serialized) struct ElectronAccessibilityTests {
    func fakeBundle(electron: Bool, asFile: Bool = false) throws -> URL {
        let app = FileManager.default.temporaryDirectory
            .appendingPathComponent("freefall-electron-\(UUID().uuidString)/Fake.app", isDirectory: true)
        let frameworks = app.appendingPathComponent("Contents/Frameworks", isDirectory: true)
        try FileManager.default.createDirectory(at: frameworks, withIntermediateDirectories: true)
        let name = electron ? "Electron Framework.framework" : "Sparkle.framework"
        let fw = frameworks.appendingPathComponent(name)
        if asFile {
            try Data().write(to: fw)
        } else {
            try FileManager.default.createDirectory(at: fw, withIntermediateDirectories: true)
        }
        return app
    }

    @Test func anAppWithTheElectronFrameworkIsElectron() throws {
        let app = try fakeBundle(electron: true)
        defer { try? FileManager.default.removeItem(at: app.deletingLastPathComponent()) }
        #expect(ElectronAccessibility.isElectron(bundleURL: app))
    }

    @Test func otherAppsAreNot() throws {
        let app = try fakeBundle(electron: false)
        defer { try? FileManager.default.removeItem(at: app.deletingLastPathComponent()) }
        #expect(!ElectronAccessibility.isElectron(bundleURL: app))
        #expect(!ElectronAccessibility.isElectron(bundleURL: nil))
        #expect(!ElectronAccessibility.isElectron(bundleURL: URL(fileURLWithPath: "/System/Applications/TextEdit.app")))
        // A file with the framework's name is no framework.
        let file = try fakeBundle(electron: true, asFile: true)
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        #expect(!ElectronAccessibility.isElectron(bundleURL: file))
    }

    @Test func eachProcessIsCheckedOnceAndWrittenUntilItTakes() {
        ElectronAccessibility.reset()
        defer { ElectronAccessibility.reset() }
        let key = ElectronAccessibility.Key(pid: 4242, launched: 1)
        var checks = 0
        let electron = { checks += 1; return true }
        #expect(ElectronAccessibility.claim(key, isElectron: electron))
        ElectronAccessibility.record(key, ok: false)  // the app was not ready: try again later
        #expect(ElectronAccessibility.claim(key, isElectron: electron))
        ElectronAccessibility.record(key, ok: true)
        #expect(!ElectronAccessibility.claim(key, isElectron: electron))  // done once per process
        #expect(checks == 1)  // the bundle is looked at once
        // The same pid in a new process (another launch) is a new process.
        #expect(ElectronAccessibility.claim(.init(pid: 4242, launched: 2), isElectron: electron))
    }

    @Test func aRefusingAppIsGivenUpOn() {
        ElectronAccessibility.reset()
        defer { ElectronAccessibility.reset() }
        let key = ElectronAccessibility.Key(pid: 4343, launched: 1)
        for _ in 0..<ElectronAccessibility.maxAttempts {
            #expect(ElectronAccessibility.claim(key, isElectron: { true }))
            ElectronAccessibility.record(key, ok: false)
        }
        #expect(!ElectronAccessibility.claim(key, isElectron: { true }))
    }

    @Test func otherAppsAreNeverWritten() {
        ElectronAccessibility.reset()
        defer { ElectronAccessibility.reset() }
        let key = ElectronAccessibility.Key(pid: 4444, launched: 1)
        var checks = 0
        #expect(!ElectronAccessibility.claim(key, isElectron: { checks += 1; return false }))
        #expect(!ElectronAccessibility.claim(key, isElectron: { checks += 1; return false }))
        #expect(checks == 1)
    }

    @Test func enablingNothingOrItselfIsANoOp() {
        ElectronAccessibility.enable(for: nil)
        ElectronAccessibility.enable(for: NSRunningApplication.current)  // never this process
    }
}
