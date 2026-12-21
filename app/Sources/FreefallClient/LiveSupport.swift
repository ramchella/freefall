import AVFoundation
import CoreAudio
import AppKit
import FreefallCore

extension AXNode: ContextNode {}

/// Answers `ax.query`: the actionable elements of the target app (or, only
/// in a session without a target, the frontmost app) with their frames in
/// screenshot pixels. The brain matches spoken targets ("the search field",
/// "the second result") against these before it pays for a grounding model.
public enum AXSearch {
    static let roles: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union([
        "AXStaticText", "AXCell", "AXRow", "AXImage", "AXLink", "AXDisclosureTriangle",
    ])
    /// Containers listed only when the page or app names them (aria-label,
    /// title): a scrolling pane, a region, a list. Without them "scroll the
    /// changelog" matched only the heading above the pane, and a scroll there
    /// moved the page (final sanity run). Unnamed layout groups stay out, and
    /// at most `containerLimit` per table, so controls are never crowded out.
    static let containerRoles: Set<String> = ["AXGroup", "AXScrollArea", "AXList", "AXOutline", "AXTable"]
    static let containerLimit = 40

    /// The app AX may read. With a target set, only that target: the process
    /// instance the capture is bound to (pid plus start time) when there is
    /// one, else the target by name, bundle id or pid; nil when it is not
    /// running. Never another app then, not even the frontmost one. Only a
    /// session without a target falls back to the frontmost app.
    public static func app(target: String?, bound: ProcessIdentity? = nil) -> NSRunningApplication? {
        if let t = target {
            if let b = bound {
                guard ProcessIdentity.stillBound(b, current: ProcessIdentity.of(b.pid)) else { return nil }
                return NSRunningApplication(processIdentifier: b.pid)
            }
            return ScreenCapturer.targetProcess(t)
        }
        let own = ProcessInfo.processInfo.processIdentifier
        if let f = Apps.frontmost, f.processIdentifier != own { return f }
        return nil
    }

    /// Password fields (NSSecureTextField reports role AXTextField with
    /// subrole AXSecureTextField) are never listed, so their values never leave.
    public static func isSecure(role: String, subrole: String) -> Bool {
        ElementContext.isSecure(role: role, subrole: subrole)
    }

    /// The role the brain sees. A search field is a text field with subrole
    /// AXSearchField and is reported as AXSearchField: the safety gate lets
    /// Return there search without asking, and never trusts a field's label
    /// for that ("Email address" is a form field).
    public static func reportedRole(role: String, subrole: String) -> String {
        role == "AXTextField" && subrole == "AXSearchField" ? "AXSearchField" : role
    }

    public static func elements(of a: NSRunningApplication?, mapping: Mapping?, limit: Int = 300, maxNodes: Int = 4000, focusedWindowOnly: Bool = false) -> (String?, [AXElementInfo]) {
        let (name, found) = collect(of: a, mapping: mapping, limit: limit, maxNodes: maxNodes, focusedWindowOnly: focusedWindowOnly)
        return (name, found.map(\.1))
    }

    /// The walk behind `elements` and the element table (`ElementReader`):
    /// each listed element with its AX handle.
    static func collect(of a: NSRunningApplication?, mapping: Mapping?, limit: Int, maxNodes: Int, focusedWindowOnly: Bool = false) -> (String?, [(AXNode, AXElementInfo)]) {
        guard let a, let m = mapping else { return (nil, []) }
        ElectronAccessibility.enable(for: a)  // an Electron app's tree, once per process
        let root = AXNode.application(pid: a.processIdentifier)
        var out: [(AXNode, AXElementInfo)] = []
        let windows = focusedWindowOnly ? root.node(kAXFocusedWindowAttribute).map { [$0] } ?? [] : root.allWindows
        // Open menus, popovers, sheets and dialogs are walked first, so the
        // node and element caps never cut them for controls behind them.
        // Only this app's tree: the same root, the same secure-field rule.
        let transient = transientRoots(root, windows: windows)
        // Each node with the nearest named ancestor and the dialog text it
        // inherits (ElementContext), for the brain's safety gate, and the
        // open container it sits in (`layer`).
        // The last field is true only for an open container's own entry.
        var stack: [(AXNode, String, String, String?, Bool)] = windows.map { ($0, "", "", nil, false) }
        // An open container starts with the dialog text of the dialog it sits
        // in (a popover in a "Delete account?" dialog window), as it would
        // have had walked from its window: the gate reads it.
        stack += transient.reversed().map { ($0.node, "", ElementContext.inheritedDialogText($0.node), $0.layer, true) }
        var seen = 0, containers = 0
        while let (n, ancestor, dialog, inherited, isRoot) = stack.popLast(), seen < maxNodes, out.count < limit {
            seen += 1
            // An open container is walked once, from its own entry: not again
            // from its window, nor from a dialog window it sits in (a popover
            // or sheet inside a dialog).
            if !isRoot, transient.contains(where: { CFEqual($0.node.element, n.element) }) { continue }
            let role = n.role, subrole = n.subrole
            if isSecure(role: role, subrole: subrole) { continue }  // and nothing under it
            let layer = ElementContext.layer(role: role, subrole: subrole) ?? inherited
            let title = n.title, label = n.label
            let namedContainer = containerRoles.contains(role) && !(title.isEmpty && label.isEmpty) && containers < containerLimit
            if roles.contains(role) || namedContainer, let f = n.frame, f.width > 1, f.height > 1,
               // Clipped to the capture on every side: a pane scrolled partly
               // out of view (its top above the window) is listed by its
               // visible part, not dropped (final sanity run: "scroll the
               // changelog" right after a page scroll found no pane).
               let p0 = m.toShot(max(f.minX, m.display.x), max(f.minY, m.display.y)), let p1 = m.toShot(min(f.maxX, m.display.x + m.display.widthPt - 0.5),
                                                                     min(f.maxY, m.display.y + m.display.heightPt - 0.5))
            {
                let id = n.identifier
                let placeholder = n.string("AXPlaceholderValue") ?? ""
                let help = String((n.string(kAXHelpAttribute) ?? "").prefix(ElementContext.nameLimit))
                let value = String((n.value ?? "").prefix(120))
                let named = !(title.isEmpty && label.isEmpty && id.isEmpty && placeholder.isEmpty && value.isEmpty)
                if named || n.isText || ElementContext.listsUnnamed(pressable: AXNode.pressRoles.contains(role), help: help, ancestor: ancestor) {
                    let unnamed = title.isEmpty && label.isEmpty && placeholder.isEmpty && help.isEmpty && id.isEmpty
                    if namedContainer && !roles.contains(role) { containers += 1 }
                    out.append((n, AXElementInfo(role: reportedRole(role: role, subrole: subrole), title: title.nilIfEmpty, label: label.nilIfEmpty, placeholder: placeholder.nilIfEmpty,
                                                 id: id.nilIfEmpty, value: value.nilIfEmpty,
                                                 x: p0.x, y: p0.y, w: max(1, p1.x - p0.x), h: max(1, p1.y - p0.y),
                                                 help: help.nilIfEmpty, ancestor: unnamed ? ancestor.nilIfEmpty : nil,
                                                 dialog: dialog.nilIfEmpty, layer: layer)))
                }
            }
            // Text fields and buttons rarely hold more actionable children.
            if !AXNode.textRoles.contains(role) {
                let own = title.isEmpty ? label : title
                let childAncestor = ElementContext.ancestor(role: role, ownName: own, inherited: ancestor)
                let childDialog = ElementContext.isDialog(role: role, subrole: subrole, title: own) ? dialogText(n, title: own) : dialog
                stack.append(contentsOf: n.children.reversed().map { ($0, childAncestor, childDialog, layer, false) })
            }
        }
        return (a.localizedName, out)
    }

    /// The app's open menus, popovers, sheets and dialogs, found cheaply
    /// (a few attribute reads, no tree walk): dialog windows, sheets and
    /// popovers directly in a window, menus and popovers hanging off the
    /// app (context and pop-up menus), the open menu of the menu bar, and
    /// the container the focused element sits in. Closed menus have no
    /// frame and are left out. Never another app: everything comes from `root`.
    static func transientRoots(_ root: AXNode, windows: [AXNode]) -> [(node: AXNode, layer: String)] {
        var out: [(node: AXNode, layer: String)] = []
        func add(_ n: AXNode) {
            guard let layer = ElementContext.layer(role: n.role, subrole: n.subrole) else { return }
            guard let f = n.frame, f.width > 1, f.height > 1 else { return }
            if out.contains(where: { CFEqual($0.node.element, n.element) }) { return }
            out.append((n, layer))
        }
        root.children.forEach(add)  // context and pop-up menus
        for w in windows {
            add(w)  // a dialog or alert window
            w.children.forEach(add)  // its sheet or popover
        }
        // An open menu bar menu hangs off its selected item.
        if let bar = root.node(kAXMenuBarAttribute) {
            for item in bar.children where (item.attr(kAXSelectedAttribute) as? Bool) == true { item.children.forEach(add) }
        }
        // Focus sits in what just opened (a menu item, a popover's field).
        var p = root.focused
        for _ in 0..<16 {
            guard let n = p else { break }
            let role = n.role
            if ElementContext.layer(role: role, subrole: n.subrole) != nil {
                add(n)
                break
            }
            if role == "AXApplication" || role == "AXWindow" { break }
            p = n.parent
        }
        return out
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    static func dialogText(_ d: AXNode, title: String, maxNodes: Int = 80) -> String {
        ElementContext.dialogText(of: d, title: title, maxNodes: maxNodes)
    }

    /// The focused element of the app AX may read (`app(target:bound:)`):
    /// its role, name (title, description, placeholder, help, else its
    /// nearest named ancestor) and the dialog around it. Never a value.
    /// Call it off the main thread: an app that hangs answers late.
    public static func focus(of a: NSRunningApplication?, allowSystemFocus: Bool = false) -> (role: String, title: String, context: String)? {
        guard let a else { return nil }
        // An Electron app (ClickUp, Slack) names its focused text input only
        // once its accessibility tree is on.
        ElectronAccessibility.enable(for: a)
        let root = AXNode.application(pid: a.processIdentifier)
        AXUIElementSetMessagingTimeout(root.element, 0.1)
        let element = root.focused ?? root.node(kAXFocusedWindowAttribute)?.focused
            ?? (allowSystemFocus && Apps.frontmost?.processIdentifier == a.processIdentifier ? AXNode.systemWide.focused : nil)
        guard let f = element, f.pid == a.processIdentifier else { return nil }
        let role = isSecure(role: f.role, subrole: f.subrole) ? "AXSecureTextField" : reportedRole(role: f.role, subrole: f.subrole)
        var title = ElementContext.name(title: f.title, label: f.label, placeholder: f.string("AXPlaceholderValue") ?? "",
                                        help: f.string(kAXHelpAttribute) ?? "")
        var context = ""
        var p = f.parent
        var depth = 0
        while let n = p, depth < 12, n.role != "AXApplication" {
            depth += 1
            let own = n.title.isEmpty ? n.label : n.title
            if title.isEmpty, n.role != "AXWindow", !own.isEmpty { title = String(own.prefix(ElementContext.nameLimit)) }
            if context.isEmpty, ElementContext.isDialog(role: n.role, subrole: n.subrole, title: own) {
                context = dialogText(n, title: own)
            }
            if !title.isEmpty && !context.isEmpty { break }
            p = n.parent
        }
        return (role, title, context)
    }

    /// The app's on-screen window rectangles in frame pixels (the same
    /// rectangles the capture mask keeps), so the brain can check that a
    /// frame shows nothing outside them.
    public static func windowRects(of a: NSRunningApplication?, mapping: Mapping?, focusedWindowOnly: Bool = false) -> [[Int]] {
        guard let a, let m = mapping else { return [] }
        if focusedWindowOnly {
            guard let f = AXNode.application(pid: a.processIdentifier).node(kAXFocusedWindowAttribute)?.frame else { return [] }
            return CaptureSource.maskRects(windows: [(f.minX, f.minY, f.width, f.height)], mapping: m)
        }
        return CaptureSource.maskRects(windows: ScreenCapturer.windowBounds(pid: a.processIdentifier), mapping: m)
    }
}

extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// Plays the live agent's voice (PCM16 24 kHz mono chunks) as it streams in.
///
/// Diagnostics (`onTrace`): how much audio was scheduled versus actually
/// played back (AVAudioPlayerNode `.dataPlayedBack` callbacks), when the
/// queue drained, and how much a flush dropped and why. Played-back means
/// the output device consumed it, not that a person heard it.
public final class VoicePlayer {
    let engine = AVAudioEngine()
    let node = AVAudioPlayerNode()
    let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24_000, channels: 1, interleaved: false)!
    var started = false
    public var onLevel: ((Double) -> Void)?
    public var onTrace: ((String, [String: String]) -> Void)?
    private let lock = NSLock()
    private var scheduled: Int64 = 0  // frames since the queue was last empty
    private var played: Int64 = 0
    private var epoch = 0
    private var utteranceStart: Double = 0
    private var lastPlayedAt: Double = 0
    private var configObserver: NSObjectProtocol?

    public init() {}

    static func ms(_ frames: Int64) -> String { String(frames * 1000 / 24_000) }

    public func play(_ pcm: Data) {
        let n = pcm.count / 2
        guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(n)) else { return }
        buf.frameLength = AVAudioFrameCount(n)
        var samples = [Int16](repeating: 0, count: n)
        _ = samples.withUnsafeMutableBytes { pcm.copyBytes(to: $0) }
        let dst = buf.floatChannelData![0]
        for i in 0..<n { dst[i] = Float(Int16(littleEndian: samples[i])) / 32768 }
        onLevel?(AudioLevel.level(samples))
        if !started {
            engine.attach(node)
            engine.connect(node, to: engine.mainMixerNode, format: format)
            do { try engine.start() } catch {
                onTrace?("speech.live.engine_failed", ["code": String((error as NSError).code)])
                return
            }
            node.play()
            started = true
            configObserver = NotificationCenter.default.addObserver(
                forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { [weak self] _ in
                self?.onTrace?("speech.output_changed", ["device": OutputDevice.name()])
            }
        }
        let (first, ep): (Bool, Int) = lock.withLock {
            let first = scheduled == played
            if first { scheduled = 0; played = 0; utteranceStart = ProcessInfo.processInfo.systemUptime }
            scheduled += Int64(n)
            return (first, epoch)
        }
        if first { onTrace?("speech.live.play_start", ["device": OutputDevice.name()]) }
        node.scheduleBuffer(buf, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            guard let self else { return }
            let drained: (String, String, String)? = self.lock.withLock {
                guard self.epoch == ep else { return nil }  // flushed: not played
                self.played += Int64(n)
                self.lastPlayedAt = ProcessInfo.processInfo.systemUptime
                guard self.played == self.scheduled else { return nil }
                return (Self.ms(self.played), String(Int((self.lastPlayedAt - self.utteranceStart) * 1000)),
                        String(format: "%.3f", self.lastPlayedAt))
            }
            if let d = drained {
                // Drained for now; more chunks of the same reply may still come.
                self.onTrace?("speech.live.drained", ["played_ms": d.0, "wall_ms": d.1, "last_buffer_mono": d.2])
            }
        }
    }

    /// Audio is scheduled that the output has not played back yet.
    public var isPlaying: Bool { started && lock.withLock { scheduled > played } }

    /// Barge-in: drop whatever is still queued. `reason` names who asked.
    public func flush(reason: String) {
        guard started else { return }
        let (dropped, playedMs): (Int64, String) = lock.withLock {
            let d = scheduled - played
            let p = Self.ms(played)
            epoch += 1
            scheduled = 0
            played = 0
            return (d, p)
        }
        if dropped > 0 || reason != "unspecified" {
            onTrace?("speech.live.flush", ["reason": reason, "dropped_ms": Self.ms(dropped), "played_ms": playedMs])
        }
        node.stop()
        node.play()
    }

    public func stop() {
        guard started else { return }
        flush(reason: "player_stopped")
        node.stop()
        engine.stop()
        started = false
    }
}

/// The current default output device's name (diagnostics only).
public enum OutputDevice {
    public static func name() -> String {
        var id = AudioObjectID(0)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
                                              mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &id) == noErr else { return "unknown" }
        var name: Unmanaged<CFString>?
        size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        addr.mSelector = kAudioObjectPropertyName
        guard AudioObjectGetPropertyData(id, &addr, 0, nil, &size, &name) == noErr, let n = name else { return "unknown" }
        return n.takeRetainedValue() as String
    }
}
