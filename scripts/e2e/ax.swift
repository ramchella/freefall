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
    let l = label.lowercased()
    return [kAXTitleAttribute, kAXDescriptionAttribute, kAXIdentifierAttribute, kAXPlaceholderValueAttribute]
        .contains { str(e, $0).lowercased() == l }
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
default:
    print("unknown"); exit(2)
}
