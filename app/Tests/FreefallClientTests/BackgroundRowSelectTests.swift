import ApplicationServices
import Foundation
import Testing
@testable import FreefallClient

/// A Background click on a sidebar row with nothing to press or focus selects
/// the row through Accessibility instead of reporting pid-posted events that
/// SwiftUI outlines ignore (upstream #1297, #1499). No app is opened.
@Suite struct BackgroundRowSelectTests {
    // An element of this process with no AX tree behind it: no role, no
    // parent, nothing pressable, so axClick reaches the selection step.
    let hit = AXNode(AXUIElementCreateApplication(getpid()))

    @Test func aRowWithNothingToPressIsSelected() {
        let ex = Executor(mode: .background, poster: RecordingPoster())
        ex.ownPID = -1  // `hit` is this process: stand in for another app (own input is refused)
        var asked = 0
        ex.axSelect = { _ in asked += 1; return true }
        let out = ex.axClick(hit, planned: [], cursor: CGPoint(x: 102, y: 390))
        #expect(asked == 1)
        #expect(out?.ok == true && out?.via == "ax-select")
    }

    @Test func aRefusedSelectionFallsBackToEvents() {
        let ex = Executor(mode: .background, poster: RecordingPoster())
        ex.ownPID = -1  // `hit` is this process: stand in for another app (own input is refused)
        ex.axSelect = { _ in false }
        #expect(ex.axClick(hit, planned: [], cursor: CGPoint(x: 102, y: 390)) == nil)
    }

    @Test func onlyRowsAndCellsAreSelected() {
        // Not a row, cell or outline row, and no ancestor: nothing to select.
        #expect(!hit.selectByAX())
        #expect(AXNode.selectRoles == ["AXRow", "AXCell", "AXOutlineRow"])
    }
}
