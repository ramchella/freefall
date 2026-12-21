import CoreGraphics
import Foundation

/// Freefall's own windows as the drive-mode click check sees them. AppKit
/// state lives on the main thread, but commands run on the input queue, and
/// `ClientSession.halt` waits on that queue from main, so the check cannot
/// ask main. The overlay publishes here instead and the check reads a copy.
public enum OwnWindows {
    private static let lock = NSLock()
    private static var clickThrough: Set<Int> = []
    private static var takingClicks: [String: [CGRect]] = [:]

    /// Record whether window `number` ignores mouse events right now.
    public static func set(_ number: Int, ignoresMouseEvents: Bool) {
        guard number > 0 else { return }
        lock.lock()
        defer { lock.unlock() }
        if ignoresMouseEvents { clickThrough.insert(number) } else { clickThrough.remove(number) }
    }

    /// Parts of click-through windows that still take clicks (Quartz global
    /// points), e.g. the overlay's pill, which turns mouse events on as soon
    /// as the pointer reaches it. Each `source` (the pill, the drawings)
    /// keeps its own list.
    public static func setTakingClicks(_ rects: [CGRect], source: String = "pill") {
        lock.lock()
        defer { lock.unlock() }
        takingClicks[source] = rects
    }

    /// What our window `number` that takes clicks is ("command box"), for the
    /// error when it covers the target; nil forgets it (on close).
    public static func setLabel(_ number: Int, _ label: String?) {
        guard number > 0 else { return }
        lock.lock()
        defer { lock.unlock() }
        labels[number] = label
    }
    private static var labels: [Int: String] = [:]

    public static func snapshot() -> (clickThrough: Set<Int>, takingClicks: [CGRect], labels: [Int: String]) {
        lock.lock()
        defer { lock.unlock() }
        // While Freefall drives the pointer the pill is click-through: it never blocks.
        let busy = ProcessInfo.processInfo.systemUptime < agentPointerUntil
        let sources = takingClicks.keys.sorted().filter { !(busy && $0 == "pill") }
        return (clickThrough, sources.flatMap { takingClicks[$0] ?? [] }, labels)
    }

    /// Full-screen overlay panels (the companion layer, the drawing layer). They
    /// turn mouse events on while the pointer is over the pill or a drawing; the
    /// click check then counts only those parts (`setTakingClicks`), never the
    /// whole screen-sized panel. Drive moves the real pointer, so it often passes
    /// over the pill: the panel then blocked every point ("Blocked by another app").
    private static var overlays: Set<Int> = []
    /// Freefall itself is moving the pointer and clicking (Drive): the overlay
    /// stays click-through so its pill never takes that click, and the click
    /// check does not count the pill. Set by the executor around its events.
    private static var agentPointerUntil: Double = 0
    public static func setAgentPointer(_ on: Bool, now: Double = ProcessInfo.processInfo.systemUptime) {
        lock.lock()
        defer { lock.unlock() }
        agentPointerUntil = on ? now + 5 : now + 0.15  // a short tail after the last event
    }
    public static func agentPointer(now: Double = ProcessInfo.processInfo.systemUptime) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return now < agentPointerUntil
    }
    public static func markOverlay(_ number: Int) {
        guard number > 0 else { return }
        lock.lock()
        defer { lock.unlock() }
        overlays.insert(number)
    }
    public static var overlayNumbers: Set<Int> {
        lock.lock()
        defer { lock.unlock() }
        return overlays
    }

    /// The drawing layer's windows and whether frames may show them
    /// (Settings > Drawings: "Let the model see its drawings"). Read by the
    /// capture filter.
    private static var drawWindows: [UInt32] = []
    private static var drawVisible = true

    public static func setDrawWindows(_ ids: [UInt32], visible: Bool) {
        lock.lock()
        defer { lock.unlock() }
        drawWindows = ids
        drawVisible = visible
    }

    public static func drawLayer() -> (ids: [UInt32], visible: Bool) {
        lock.lock()
        defer { lock.unlock() }
        return (drawWindows, drawVisible)
    }
}
