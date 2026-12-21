import Foundation
import Testing
@testable import FreefallCore

/// Open menus, popovers, sheets and dialogs are listed first in the element
/// table, so the cap never cuts them and their numbers come first.
@Suite struct TransientTargetsTests {
    func entry(_ role: String, _ title: String, y: Int, layer: String? = nil, enabled: Bool = true) -> ElementEntry<Int> {
        let info = AXElementInfo(role: role, title: title, x: 10, y: y, w: 60, h: 20, layer: layer)
        let snap = ElementSnapshot(role: role, name: title, frame: [10, Double(y), 60, 20], enabled: enabled, pid: 42)
        return ElementEntry(info: info, actionable: role != "AXStaticText", snapshot: snap, ref: y)
    }

    @Test func containersThatOpenOnTopHaveALayer() {
        #expect(ElementContext.layer(role: "AXMenu", subrole: "") == "menu")
        #expect(ElementContext.layer(role: "AXPopover", subrole: "") == "popover")
        #expect(ElementContext.layer(role: "AXSheet", subrole: "") == "sheet")
        #expect(ElementContext.layer(role: "AXWindow", subrole: "AXDialog") == "dialog")
        #expect(ElementContext.layer(role: "AXWindow", subrole: "AXSystemDialog") == "dialog")
        #expect(ElementContext.layer(role: "AXGroup", subrole: "AXApplicationDialog") == "dialog")
        #expect(ElementContext.layer(role: "AXWindow", subrole: "AXStandardWindow") == nil)
        #expect(ElementContext.layer(role: "AXMenuBar", subrole: "") == nil)  // the menu bar is always there
        #expect(ElementContext.layer(role: "AXGroup", subrole: "") == nil)
    }

    @Test func anOpenPopoverIsListedBeforeTheWindowBehindIt() {
        // Duplicate labels: the window's Archive sits higher on screen, the popover's lower.
        let items = [
            entry("AXButton", "Archive", y: 100),
            entry("AXButton", "Send", y: 100),
            entry("AXButton", "Archive", y: 300, layer: "popover"),
            entry("AXButton", "Keep", y: 330, layer: "popover"),
            entry("AXStaticText", "More actions", y: 280, layer: "popover"),
        ]
        let (out, cut) = ElementOrdering.numbered(items)
        #expect(!cut)
        #expect(out.map(\.info.title) == ["Archive", "Keep", "More actions", "Archive", "Send"])
        #expect(out.map(\.info.layer) == ["popover", "popover", "popover", nil, nil])
        #expect(out.map(\.info.n) == [1, 2, 3, 4, 5])
    }

    @Test func theCapNeverCutsAnOpenMenuForControlsBehindIt() {
        var items = (0..<20).map { entry("AXButton", "Row \($0)", y: 40 + 20 * $0) }
        items.append(entry("AXMenuItem", "Rename", y: 900, layer: "menu"))
        items.append(entry("AXMenuItem", "Archive", y: 920, layer: "menu"))
        let (out, cut) = ElementOrdering.numbered(items, limit: 5)
        #expect(cut)
        #expect(out.prefix(2).map(\.info.title) == ["Rename", "Archive"])
    }

    @Test func disabledItemsInAMenuStillComeBeforeTheWindow() {
        let items = [entry("AXButton", "Send", y: 10), entry("AXMenuItem", "Paste", y: 50, layer: "menu", enabled: false)]
        #expect(ElementOrdering.numbered(items).0.map(\.info.title) == ["Paste", "Send"])
    }

    @Test func layerTravelsOnTheWireAndIsOmittedWhenNil() throws {
        let enc = JSONEncoder()
        let on = try JSONSerialization.jsonObject(with: enc.encode(AXElementInfo(role: "AXMenuItem", title: "Rename", x: 1, y: 2, w: 3, h: 4, layer: "menu"))) as? [String: Any]
        #expect(on?["layer"] as? String == "menu")
        let off = try JSONSerialization.jsonObject(with: enc.encode(AXElementInfo(role: "AXButton", x: 1, y: 2, w: 3, h: 4))) as? [String: Any]
        #expect(off?["layer"] == nil)
    }

    /// A popover, menu or sheet is walked from its own entry, not from its
    /// window. It still carries the text of the dialog it sits in, so the
    /// gate keeps asking before "OK" in "Delete account? This cannot be undone."
    @Test func aPopoverInADialogWindowKeepsTheDialogText() {
        let app = FakeNode("AXApplication")
        let dialog = app.add(FakeNode("AXWindow", subrole: "AXDialog", title: "Delete account?"))
        dialog.add(FakeNode("AXStaticText", value: "This cannot be undone."))
        dialog.add(FakeNode("AXSecureTextField", value: "hunter2"))
        let popover = dialog.add(FakeNode("AXGroup")).add(FakeNode("AXPopover"))
        popover.add(FakeNode("AXButton", title: "OK"))

        let text = ElementContext.inheritedDialogText(popover)
        #expect(text.contains("Delete account?"))
        #expect(text.contains("This cannot be undone."))
        #expect(!text.contains("hunter2"))
    }

    @Test func aPopoverInAPlainWindowOrAMenuOfTheAppHasNoDialogText() {
        let app = FakeNode("AXApplication")
        let window = app.add(FakeNode("AXWindow", subrole: "AXStandardWindow", title: "Inbox"))
        window.add(FakeNode("AXStaticText", value: "Delete account? This cannot be undone."))
        let popover = window.add(FakeNode("AXPopover"))
        #expect(ElementContext.inheritedDialogText(popover) == "")
        let menu = app.add(FakeNode("AXMenuBar")).add(FakeNode("AXMenu"))
        #expect(ElementContext.inheritedDialogText(menu) == "")
    }

    /// The gate judged a listed OK button by its dialog's question. The
    /// client re-reads that question right before acting (Executor
    /// `executeElement`) and refuses when it changed, though the button kept
    /// its name, process and frame.
    @Test func aListedButtonInADialogIsRecheckedAgainstItsQuestion() {
        let app = FakeNode("AXApplication")
        let sheet = app.add(FakeNode("AXWindow")).add(FakeNode("AXSheet"))
        let ok = sheet.add(FakeNode("AXGroup")).add(FakeNode("AXButton", title: "OK"))
        let question = sheet.add(FakeNode("AXStaticText", value: "Open   file A?"))
        func listed() -> ElementSnapshot {
            let text = ElementContext.inheritedDialogText(ok)
            let info = AXElementInfo(role: "AXButton", title: "OK", x: 10, y: 20, w: 60, h: 20,
                                     dialog: text.isEmpty ? nil : text, layer: "sheet")
            let snap = ElementSnapshot(role: "AXButton", name: "OK", frame: [10, 20, 60, 20], enabled: true, pid: 42)
            return ElementEntry(info: info, actionable: true, snapshot: snap, ref: 0).snapshot
        }
        let then = listed()
        #expect(then.dialog == "Open file A?")
        #expect(ElementContext.currentDialogText(from: ok.parent) { _ in true } == then.dialog)

        sheet.children.removeAll { $0 === question }
        sheet.add(FakeNode("AXStaticText", value: "Delete all files?"))
        #expect(ElementContext.currentDialogText(from: ok.parent) { _ in true } != then.dialog)
        // The question gone: a listed sheet without text is "" and still checked.
        sheet.children.removeLast()
        #expect(listed().dialog == "")
        #expect(ElementContext.currentDialogText(from: ok.parent) { _ in true } != then.dialog)
        // Outside a dialog nothing is re-read.
        let plain = ElementEntry(info: AXElementInfo(role: "AXButton", title: "OK", x: 1, y: 2, w: 3, h: 4), actionable: true,
                                 snapshot: ElementSnapshot(role: "AXButton", name: "OK", frame: [1, 2, 3, 4], enabled: true, pid: 42), ref: 0)
        #expect(plain.snapshot.dialog == nil)
    }

    /// A recheck that cannot read the whole dialog (another process, a stop,
    /// too deep, a password field above) has not verified it.
    @Test func aDialogRecheckThatCannotFinishIsNotAMatch() {
        let dialog = FakeNode("AXWindow", subrole: "AXDialog", label: "Review")
        let ok = dialog.add(FakeNode("AXGroup")).add(FakeNode("AXButton", title: "OK"))
        let question = dialog.add(FakeNode("AXStaticText", value: "Open file A?"))
        let hidden = dialog.add(FakeNode("AXSecureTextField")).add(FakeNode("AXStaticText", value: "hunter2"))
        #expect(ElementContext.currentDialogText(from: ok.parent) { $0 !== hidden } == "Review Open file A?")
        #expect(ElementContext.currentDialogText(from: ok.parent) { $0 !== question } == nil)
        #expect(ElementContext.currentDialogText(from: ok.parent, maxDepth: 1) { _ in true } == nil)
        // No dialog up to the window: unverified, not "".
        let window = FakeNode("AXWindow")
        let button = window.add(FakeNode("AXGroup")).add(FakeNode("AXButton", title: "OK"))
        #expect(ElementContext.currentDialogText(from: button.parent) { _ in true } == nil)
        // Under a password field: never read.
        let sheet = FakeNode("AXSheet")
        let secure = sheet.add(FakeNode("AXSecureTextField")).add(FakeNode("AXButton"))
        #expect(ElementContext.currentDialogText(from: secure.parent) { _ in true } == nil)
        withExtendedLifetime(sheet) {}
    }

    @Test func aMenuInASheetTakesTheNearestDialog() {
        let app = FakeNode("AXApplication")
        let window = app.add(FakeNode("AXWindow", subrole: "AXDialog", title: "Preferences"))
        let sheet = window.add(FakeNode("AXSheet", title: "Erase disk?"))
        sheet.add(FakeNode("AXStaticText", value: "All data will be lost."))
        let menu = sheet.add(FakeNode("AXMenu"))
        let text = ElementContext.inheritedDialogText(menu)
        #expect(text.contains("Erase disk?"))
        #expect(!text.contains("Preferences"))
    }
}

/// A small accessibility tree for the context rules.
final class FakeNode: ContextNode {
    let role: String, subrole: String, title: String, label: String, value: String?
    var children: [FakeNode] = []
    weak var parent: FakeNode?

    init(_ role: String, subrole: String = "", title: String = "", label: String = "", value: String? = nil) {
        (self.role, self.subrole, self.title, self.label, self.value) = (role, subrole, title, label, value)
    }

    @discardableResult func add(_ child: FakeNode) -> FakeNode {
        child.parent = self
        children.append(child)
        return child
    }
}
