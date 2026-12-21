import Foundation
import Testing
@testable import FreefallCore

/// Drive without Input Monitoring: the session's reason maps to a problem
/// that names the switch, and the popover's button opens that pane.
@Test func driveRefusedForInputMonitoringNamesTheSwitch() throws {
    let p = try #require(InputReadiness.problem(disconnectedBecause: InputReadiness.driveNeedsInputMonitoring))
    #expect(p.id == "input-monitoring")
    #expect(p.short.count <= 40)
    #expect(p.full.contains("System Settings > Privacy & Security > Input Monitoring"))
    #expect(InputReadiness.inputMonitoringPane == "Privacy_ListenEvent")
    // Any other reason is not a permission problem.
    #expect(InputReadiness.problem(disconnectedBecause: "The network connection was lost.") == nil)
}

@Test func driveNeedsInputMonitoringOrAccessibility() {
    let none = InputReadiness.Permissions(screenRecording: true, accessibility: false, microphone: .allowed,
                                          inputMonitoring: false)
    #expect(InputReadiness.problems(none, for: .typed, drive: true, controlName: "Accessibility").map(\.id)
        == ["accessibility", "input-monitoring"])
    // Other modes never ask for it.
    #expect(InputReadiness.problems(none, for: .typed, controlName: "Accessibility").map(\.id) == ["accessibility"])
    // Either grant lets the takeover tap start.
    let monitoring = InputReadiness.Permissions(screenRecording: true, accessibility: true, microphone: .allowed,
                                                inputMonitoring: false)
    #expect(InputReadiness.problems(monitoring, for: .typed, drive: true, controlName: "Accessibility").isEmpty)
}

/// Accessibility is on, but Drive's takeover tap was refused and the Input
/// Monitoring preflight says no: Input Monitoring is what stops Drive, and
/// readiness (and readiness.json) say so instead of nothing.
@Test func driveRefusedWithAccessibilityOnIsBlockedByInputMonitoring() throws {
    var p = InputReadiness.Permissions(screenRecording: true, accessibility: true, microphone: .allowed,
                                       inputMonitoring: false, takeoverTapFailed: true)
    #expect(!p.takeoverTapWorks)
    #expect(InputReadiness.blocking(p, for: .typed, drive: true, controlName: "Accessibility")?.id == "input-monitoring")
    #expect(InputReadiness.blocking(p, for: .typed, controlName: "Accessibility") == nil, "other modes go on")
    let status = InputReadiness.Status(checkedAt: Date(), appPath: "/Applications/Freefall.app", permissions: p,
                                       provider: "Local", modelKey: "not-needed", talkShortcutProblem: nil, drive: true)
    #expect(status.problems == ["input-monitoring"])
    let json = try #require(String(data: JSONEncoder().encode(status), encoding: .utf8))
    #expect(json.contains("\"input_monitoring\":false"))
    // Turned on since: the next try may go (it reconnects and starts the tap).
    p.inputMonitoring = true
    #expect(InputReadiness.blocking(p, for: .typed, drive: true, controlName: "Accessibility") == nil)
}
