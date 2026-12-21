// Observer-side Accessibility helper for e2e runs.
//
//   ax dump <app name> [depth]          print the AX tree (role | title | desc | value | frame)
//   ax focus                            the system-wide focused app, window and element
//   ax press <app name> <label>         AXPress the first element whose title/desc matches (setup only)
//   ax set <app name> <label> <text>    set AXValue of the first matching text element (setup only)
//
// Used to read state independently of Freefall and to drive Freefall's own
// UI the way a person clicking it would (typed command box). Never used to
// perform the action under test on the target.
import ApplicationServices
import AppKit

func attr(_ e: AXUIElement, _ name: String) -> AnyObject? {
    var v: AnyObject?
    return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
}
func str(_ e: AXUIElement, _ name: String) -> String {
    guard let v = attr(e, name) else { return "" }
    if let s = v as? String { return s }
    if let n = v as? NSNumber { return n.stringValue }
    return ""
}
func frame(_ e: AXUIElement) -> String {
    var p = CGPoint.zero, s = CGSize.zero
    if let pv = attr(e, kAXPositionAttribute) { AXValueGetValue(pv as! AXValue, .cgPoint, &p) }
    if let sv = attr(e, kAXSizeAttribute) { AXValueGetValue(sv as! AXValue, .cgSize, &s) }
    return "\(Int(p.x)),\(Int(p.y)) \(Int(s.width))x\(Int(s.height))"
}
func children(_ e: AXUIElement) -> [AXUIElement] { (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }
func app(_ name: String) -> AXUIElement? {
    guard let a = NSWorkspace.shared.runningApplications.first(where: { $0.localizedName == name }) else { return nil }
    return AXUIElementCreateApplication(a.processIdentifier)
}
func line(_ e: AXUIElement) -> String {
    let v = str(e, kAXValueAttribute)
    return "\(str(e, kAXRoleAttribute)) | \(str(e, kAXTitleAttribute)) | \(str(e, kAXDescriptionAttribute)) | \(v.prefix(120)) | \(frame(e))"
}
func walk(_ e: AXUIElement, _ depth: Int, _ max: Int, _ visit: (AXUIElement, Int) -> Bool) -> Bool {
    if visit(e, depth) { return true }
    if depth >= max { return false }
    for c in children(e) { if walk(c, depth + 1, max, visit) { return true } }
    return false
}
func matches(_ e: AXUIElement, _ label: String) -> Bool {
    if str(e, kAXRoleAttribute) == "AXMenuItem" { return false }
    return [kAXTitleAttribute, kAXDescriptionAttribute, kAXIdentifierAttribute, kAXPlaceholderValueAttribute]
        .contains { str(e, $0) == label }
}

let args = CommandLine.arguments
guard args.count >= 2 else { print("usage: ax dump|focus|press|set ..."); exit(2) }
switch args[1] {
case "dump":
    guard args.count >= 3, let a = app(args[2]) else { print("no app"); exit(1) }
    let maxDepth = args.count >= 4 ? Int(args[3]) ?? 30 : 30
    _ = walk(a, 0, maxDepth) { e, d in print(String(repeating: "  ", count: d) + line(e)); return false }
case "focus":
    let sys = AXUIElementCreateSystemWide()
    let fa = attr(sys, kAXFocusedApplicationAttribute).map { $0 as! AXUIElement }
    var out: [String: String] = [:]
    if let fa {
        var pid: pid_t = 0; AXUIElementGetPid(fa, &pid)
        out["app"] = NSRunningApplication(processIdentifier: pid)?.localizedName ?? "?"
        out["app_bundle"] = NSRunningApplication(processIdentifier: pid)?.bundleIdentifier ?? "?"
        if let w = attr(fa, kAXFocusedWindowAttribute) { out["window"] = str(w as! AXUIElement, kAXTitleAttribute) }
        if let f = attr(fa, kAXFocusedUIElementAttribute) {
            let fe = f as! AXUIElement
            out["element"] = line(fe)
            out["element_dom_id"] = str(fe, "AXDOMIdentifier")
        }
    }
    let d = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    print(String(data: d, encoding: .utf8)!)
case "pressr":
    // AXPress the first element with this exact role whose title or description is exactly the label.
    guard args.count >= 5, let a = app(args[2]) else { print("no app"); exit(1) }
    var hit: AXUIElement?
    _ = walk(a, 0, 40) { e, _ in
        let want = args[4], prefix = want.hasSuffix("*") ? String(want.dropLast()) : nil
        let t = str(e, kAXTitleAttribute), d = str(e, kAXDescriptionAttribute)
        let ok = prefix.map { t.hasPrefix($0) || d.hasPrefix($0) } ?? (t == want || d == want)
        if str(e, kAXRoleAttribute) == args[3] && ok { hit = e; return true }
        return false
    }
    guard let h = hit else { print("not found"); exit(1) }
    print(AXUIElementPerformAction(h, kAXPressAction as CFString) == .success ? "pressed" : "press failed")
case "click":
    // A real left click at global point (x, y), like a person clicking (observer UI navigation only).
    let p = CGPoint(x: Double(args[2])!, y: Double(args[3])!)
    let src = CGEventSource(stateID: .hidSystemState)
    CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)!.post(tap: .cghidEventTap)
    usleep(60_000)
    CGEvent(mouseEventSource: src, mouseType: .leftMouseDown, mouseCursorPosition: p, mouseButton: .left)!.post(tap: .cghidEventTap)
    usleep(40_000)
    CGEvent(mouseEventSource: src, mouseType: .leftMouseUp, mouseCursorPosition: p, mouseButton: .left)!.post(tap: .cghidEventTap)
    print("clicked")
case "frame":
    // Print the frame of the first element with this role whose title/description starts with the label.
    guard args.count >= 5, let a = app(args[2]) else { print("no app"); exit(1) }
    _ = walk(a, 0, 40) { e, _ in
        if str(e, kAXRoleAttribute) == args[3] && (str(e, kAXTitleAttribute).hasPrefix(args[4]) || str(e, kAXDescriptionAttribute).hasPrefix(args[4])) { print(frame(e)); return true }
        return false
    }
case "closewin":
    // Press the close button of an app's window whose description or title matches.
    guard args.count >= 4, let a = app(args[2]) else { print("no app"); exit(1) }
    var done = false
    for w in children(a) where str(w, kAXRoleAttribute) == "AXWindow" && (str(w, kAXDescriptionAttribute) == args[3] || str(w, kAXTitleAttribute) == args[3]) {
        if let b = attr(w, kAXCloseButtonAttribute) { done = AXUIElementPerformAction(b as! AXUIElement, kAXPressAction as CFString) == .success }
    }
    print(done ? "closed" : "not found")
case "move":
    // Move the app's largest window to (x, y) through AX (observer perturbation only).
    guard args.count >= 5, let a = app(args[2]) else { print("no app"); exit(1) }
    func area(_ w: AXUIElement) -> CGFloat {
        var s = CGSize.zero
        if let sv = attr(w, kAXSizeAttribute) { AXValueGetValue(sv as! AXValue, .cgSize, &s) }
        return s.width * s.height
    }
    let wins = children(a).filter { str($0, kAXRoleAttribute) == "AXWindow" }
    guard let w = wins.max(by: { area($0) < area($1) }) else { print("no window"); exit(1) }
    var p = CGPoint(x: Double(args[3])!, y: Double(args[4])!)
    let v = AXValueCreate(.cgPoint, &p)!
    print(AXUIElementSetAttributeValue(w, kAXPositionAttribute as CFString, v) == .success ? "moved" : "move failed")
case "pressv":
    // AXPress the first element of a role whose value matches (popups show their choice as value).
    guard args.count >= 5, let a = app(args[2]) else { print("no app"); exit(1) }
    var hit: AXUIElement?
    _ = walk(a, 0, 40) { e, _ in if str(e, kAXRoleAttribute) == args[3] && str(e, kAXValueAttribute) == args[4] { hit = e; return true }; return false }
    guard let h = hit else { print("not found"); exit(1) }
    print(AXUIElementPerformAction(h, kAXPressAction as CFString) == .success ? "pressed" : "press failed")
case "menu":
    // List the titles of open menu items (AXMenuItem with a non-zero frame).
    guard args.count >= 3, let a = app(args[2]) else { print("no app"); exit(1) }
    _ = walk(a, 0, 40) { e, _ in
        if str(e, kAXRoleAttribute) == "AXMenuItem", !frame(e).hasSuffix("0x0") { print(str(e, kAXTitleAttribute)) }
        return false
    }
case "submit":
    // Freefall's command box: set the text, then confirm (Return), as a person typing would.
    guard args.count >= 4, let a = app(args[2]) else { print("no app"); exit(1) }
    var hit: AXUIElement?
    _ = walk(a, 0, 40) { e, _ in
        if str(e, kAXRoleAttribute) == "AXTextField", frame(e).hasSuffix("x16") || frame(e).contains("282x") { hit = e; return true }
        return false
    }
    guard let h = hit else { print("no command box"); exit(1) }
    AXUIElementSetAttributeValue(h, kAXFocusedAttribute as CFString, true as CFTypeRef)
    AXUIElementSetAttributeValue(h, kAXValueAttribute as CFString, args[3] as CFTypeRef)
    usleep(80_000)
    print(AXUIElementPerformAction(h, kAXConfirmAction as CFString) == .success ? "submitted" : "confirm failed")
case "press", "set":
    guard args.count >= 4, let a = app(args[2]) else { print("no app"); exit(1) }
    var hit: AXUIElement?
    _ = walk(a, 0, 40) { e, _ in if matches(e, args[3]) { hit = e; return true }; return false }
    guard let h = hit else { print("not found"); exit(1) }
    if args[1] == "press" {
        print(AXUIElementPerformAction(h, kAXPressAction as CFString) == .success ? "pressed" : "press failed")
    } else {
        AXUIElementSetAttributeValue(h, kAXFocusedAttribute as CFString, true as CFTypeRef)
        let r = AXUIElementSetAttributeValue(h, kAXValueAttribute as CFString, args[4] as CFTypeRef)
        print(r == .success ? "set" : "set failed \(r.rawValue)")
    }
case "talk-hold":
    // Hold control+space for N seconds from this one process, with key repeats like a real held key.
    let secs = Double(args[2]) ?? 2
    let src = CGEventSource(stateID: .hidSystemState)
    let ctrl: CGKeyCode = 59, space: CGKeyCode = 49
    let c = CGEvent(keyboardEventSource: src, virtualKey: ctrl, keyDown: true)!; c.flags = .maskControl; c.post(tap: .cghidEventTap)
    usleep(30_000)
    let s = CGEvent(keyboardEventSource: src, virtualKey: space, keyDown: true)!; s.flags = .maskControl; s.post(tap: .cghidEventTap)
    print("down \(String(format: "%.4f", ProcessInfo.processInfo.systemUptime))"); fflush(stdout)
    let end = Date().addingTimeInterval(secs)
    usleep(500_000)
    while Date() < end {
        let r = CGEvent(keyboardEventSource: src, virtualKey: space, keyDown: true)!
        r.flags = .maskControl; r.setIntegerValueField(.keyboardEventAutorepeat, value: 1); r.post(tap: .cghidEventTap)
        usleep(80_000)
    }
    let su = CGEvent(keyboardEventSource: src, virtualKey: space, keyDown: false)!; su.flags = .maskControl; su.post(tap: .cghidEventTap)
    usleep(30_000)
    let cu = CGEvent(keyboardEventSource: src, virtualKey: ctrl, keyDown: false)!; cu.flags = []; cu.post(tap: .cghidEventTap)
    print("up \(String(format: "%.4f", ProcessInfo.processInfo.systemUptime))")
case "talk-down", "talk-up":
    // Hold or release the push-to-talk keys (control + space), as a person would.
    let src = CGEventSource(stateID: .hidSystemState)
    let ctrl: CGKeyCode = 59, space: CGKeyCode = 49
    if args[1] == "talk-down" {
        let c = CGEvent(keyboardEventSource: src, virtualKey: ctrl, keyDown: true)!; c.flags = .maskControl; c.post(tap: .cghidEventTap)
        usleep(30_000)
        let s = CGEvent(keyboardEventSource: src, virtualKey: space, keyDown: true)!; s.flags = .maskControl; s.post(tap: .cghidEventTap)
    } else {
        let s = CGEvent(keyboardEventSource: src, virtualKey: space, keyDown: false)!; s.flags = .maskControl; s.post(tap: .cghidEventTap)
        usleep(30_000)
        let c = CGEvent(keyboardEventSource: src, virtualKey: ctrl, keyDown: false)!; c.flags = []; c.post(tap: .cghidEventTap)
    }
    print(args[1])
case "key":
    // ax key <keycode> [cmd|ctrl|opt|shift...]: one keystroke to the frontmost app (observer setup only).
    let src = CGEventSource(stateID: .hidSystemState)
    var flags: CGEventFlags = []
    for m in args.dropFirst(3) { switch m { case "cmd": flags.insert(.maskCommand); case "ctrl": flags.insert(.maskControl); case "opt": flags.insert(.maskAlternate); case "shift": flags.insert(.maskShift); default: break } }
    for down in [true, false] { let e = CGEvent(keyboardEventSource: src, virtualKey: CGKeyCode(Int(args[2])!), keyDown: down)!; e.flags = flags; e.post(tap: .cghidEventTap); usleep(20_000) }
    print("key")
case "windows":
    // Frontmost-first window list with owner and bounds (CGWindowList, no pixels).
    let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    for w in list where (w[kCGWindowLayer as String] as? Int ?? 0) == 0 {
        let b = w[kCGWindowBounds as String] as? [String: Any] ?? [:]
        print("\(w[kCGWindowNumber as String] ?? 0) | \(w[kCGWindowOwnerName as String] ?? "") | \(w[kCGWindowName as String] ?? "") | \(b["X"] ?? 0),\(b["Y"] ?? 0) \(b["Width"] ?? 0)x\(b["Height"] ?? 0)")
    }
default:
    print("unknown"); exit(2)
}
