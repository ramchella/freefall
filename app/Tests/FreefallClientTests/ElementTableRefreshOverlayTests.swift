import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient

/// Final sanity run: after a spoken approval, Drive clicks on the Reply button
/// were refused because Freefall's own approval pill (parked by the companion)
/// covered them. While Freefall drives the pointer, the pill never counts.
@Suite(.serialized) struct AgentPointerPillTests {
    @Test func thePillDoesNotBlockWhileFreefallDrivesThePointer() {
        let pill = CGRect(x: 500, y: 150, width: 300, height: 40)
        OwnWindows.setTakingClicks([pill], source: "pill")
        defer { OwnWindows.setTakingClicks([], source: "pill") }
        let now = ProcessInfo.processInfo.systemUptime
        OwnWindows.setAgentPointer(false, now: now - 10)  // long over
        #expect(OwnWindows.snapshot().takingClicks.contains(pill))
        OwnWindows.setAgentPointer(true)
        #expect(OwnWindows.agentPointer() && !OwnWindows.snapshot().takingClicks.contains(pill))
        OwnWindows.setAgentPointer(false, now: now - 10)
        #expect(!OwnWindows.agentPointer() && OwnWindows.snapshot().takingClicks.contains(pill))
    }
}
