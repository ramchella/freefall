import Testing
@testable import FreefallCore

/// A page that re-renders identical markup re-creates its elements: the table
/// id the brain holds stays valid, and its handles point at the new elements.
@Suite struct ElementTableRefreshTests {
    func entry(_ n: Int, _ ref: Int) -> ElementEntry<Int> {
        var info = AXElementInfo(role: "AXButton", title: "Venue options", label: nil, placeholder: nil, id: nil, value: nil,
                                 x: 10, y: 20 * n, w: 100, h: 20)
        info.n = n
        return ElementEntry(info: info, actionable: true,
                            snapshot: ElementSnapshot(role: "AXButton", name: "Venue options", frame: [10, Double(20 * n), 100, 20], enabled: true, pid: 1),
                            ref: ref)
    }

    @Test func refreshKeepsTheIdAndSwapsHandles() {
        var store = ElementTableStore<Int>()
        let id = store.add([entry(1, 100), entry(2, 200)])
        store.refresh(id, with: [entry(1, 101), entry(2, 201)])
        #expect(store.latest == id)
        #expect(store.lookup(table: id, n: 1)?.ref == 101 && store.lookup(table: id, n: 2)?.ref == 201)
    }

    @Test func refreshNeverRevivesAnEvictedTable() {
        var store = ElementTableStore<Int>(capacity: 1)
        let old = store.add([entry(1, 1)])
        _ = store.add([entry(1, 2)])
        store.refresh(old, with: [entry(1, 3)])
        #expect(store.lookup(table: old, n: 1) == nil)
    }
}
