// sim-win lane: macOS desktop probe.
//
// Answers the same question as the Windows probe with evidence: does this
// runner have an interactive desktop where the Accessibility API and input
// injection work, and what does it refuse? Prints one STEP line per check and
// writes screenshot.png, textedit-tree.txt, calc-tree.txt and probe-macos.txt.
// Every check is guarded so a refusal is evidence, not a crashed run. No
// product code is touched.

import Foundation
import AppKit
import CoreGraphics
import ApplicationServices

func log(_ s: String) {
    print(s)
    fflush(stdout)
}

@discardableResult
func shell(_ cmd: String) -> Int32 {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/bin/sh")
    p.arguments = ["-c", cmd]
    try? p.run()
    p.waitUntilExit()
    return p.terminationStatus
}

func value(_ el: AXUIElement, _ name: String) -> CFTypeRef? {
    var v: CFTypeRef?
    let e = AXUIElementCopyAttributeValue(el, name as CFString, &v)
    guard e.rawValue == 0, let v = v else { return nil }
    return v
}

func attrString(_ el: AXUIElement, _ name: String) -> String? {
    return value(el, name) as? String
}

func children(_ el: AXUIElement) -> [AXUIElement] {
    return (value(el, kAXChildrenAttribute as String) as? [AXUIElement]) ?? []
}

func dumpTree(_ el: AXUIElement, _ depth: Int, _ lines: inout [String], _ maxDepth: Int) {
    if depth > maxDepth { return }
    let r = attrString(el, kAXRoleAttribute as String) ?? "?"
    let t = attrString(el, kAXTitleAttribute as String) ?? ""
    let v = attrString(el, kAXValueAttribute as String) ?? ""
    lines.append(String(repeating: "  ", count: depth) + "\(r)|\(t)|\(v)")
    for k in children(el) { dumpTree(k, depth + 1, &lines, maxDepth) }
}

func findRole(_ el: AXUIElement, _ role: String, _ depth: Int) -> AXUIElement? {
    if depth > 10 { return nil }
    if attrString(el, kAXRoleAttribute as String) == role { return el }
    for k in children(el) { if let f = findRole(k, role, depth + 1) { return f } }
    return nil
}

func findLabel(_ el: AXUIElement, _ label: String, _ depth: Int) -> AXUIElement? {
    if depth > 12 { return nil }
    if attrString(el, kAXTitleAttribute as String) == label { return el }
    if attrString(el, kAXDescriptionAttribute as String) == label { return el }
    for k in children(el) { if let f = findLabel(k, label, depth + 1) { return f } }
    return nil
}

log("=== macOS desktop probe \(Date()) ===")
log("user=\(NSUserName()) uid=\(getuid()) host=\(ProcessInfo.processInfo.hostName)")

let trusted = AXIsProcessTrusted()
log("STEP ax_trusted: \(trusted ? "OK" : "NO")")

let main = CGMainDisplayID()
log("STEP display_size: OK \(CGDisplayPixelsWide(main))x\(CGDisplayPixelsHigh(main))")

let cap = shell("screencapture -x screenshot.png")
log("STEP screencapture: \(cap == 0 ? "OK" : "FAIL") rc=\(cap) file=screenshot.png")
if let data = try? Data(contentsOf: URL(fileURLWithPath: "screenshot.png")),
   let rep = NSBitmapImageRep(data: data) {
    let w = rep.pixelsWide, h = rep.pixelsHigh
    var nonblack = 0, total = 0
    for x in stride(from: 0, to: w, by: 40) {
        for y in stride(from: 0, to: h, by: 40) {
            total += 1
            if let c = rep.colorAt(x: x, y: y) {
                if c.redComponent > 0.06 || c.greenComponent > 0.06 || c.blueComponent > 0.06 { nonblack += 1 }
            }
        }
    }
    log("STEP screenshot: OK nonblack=\(nonblack)/\(total)")
} else {
    log("STEP screenshot: FAIL no image")
}

let sys = AXUIElementCreateSystemWide()
var focused: CFTypeRef?
let ferr = AXUIElementCopyAttributeValue(sys, kAXFocusedUIElementAttribute as CFString, &focused)
log("STEP ax_focused: \(ferr.rawValue == 0 ? "OK" : "FAIL") error=\(ferr.rawValue)")

let rc = shell("open -a TextEdit")
log("STEP textedit_start: \(rc == 0 ? "OK" : "FAIL") rc=\(rc)")
Thread.sleep(forTimeInterval: 2.0)

var texteditPid: pid_t = -1
let teApps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.TextEdit")
if let first = teApps.first { texteditPid = first.processIdentifier }
log("STEP textedit_pid: \(texteditPid)")

var teLines: [String] = []
if texteditPid > 0 {
    let appEl = AXUIElementCreateApplication(texteditPid)
    dumpTree(appEl, 0, &teLines, 6)
}
try? teLines.joined(separator: "\n").write(toFile: "textedit-tree.txt", atomically: true, encoding: .utf8)
log("STEP textedit_tree: OK lines=\(teLines.count) file=textedit-tree.txt")

let src = CGEventSource(stateID: .combinedSessionState)
let down = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: true)
let up = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: false)
let typed = Array("Hello OSO".utf16)
down?.keyboardSetUnicodeString(stringLength: typed.count, unicodeString: typed)
down?.post(tap: .cgSessionEventTap)
up?.post(tap: .cgSessionEventTap)
Thread.sleep(forTimeInterval: 1.0)
log("STEP cgevent_type: OK sent=Hello OSO")

var readback = ""
if texteditPid > 0 {
    let appEl = AXUIElementCreateApplication(texteditPid)
    let wins = (value(appEl, kAXWindowsAttribute as String) as? [AXUIElement]) ?? []
    if let win = wins.first {
        if let ta = findRole(win, "AXTextArea", 0) {
            readback = attrString(ta, kAXValueAttribute as String) ?? ""
        }
    }
}
log("STEP textedit_readback: OK text=\(readback)")

let crc = shell("open -a Calculator")
log("STEP calc_start: \(crc == 0 ? "OK" : "FAIL") rc=\(crc)")
Thread.sleep(forTimeInterval: 2.0)

var calcPid: pid_t = -1
let calcApps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.calculator")
if let first = calcApps.first { calcPid = first.processIdentifier }
log("STEP calc_pid: \(calcPid)")

var calcLines: [String] = []
if calcPid > 0 {
    let appEl = AXUIElementCreateApplication(calcPid)
    dumpTree(appEl, 0, &calcLines, 8)
}
try? calcLines.joined(separator: "\n").write(toFile: "calc-tree.txt", atomically: true, encoding: .utf8)
log("STEP calc_tree: OK lines=\(calcLines.count) file=calc-tree.txt")

if calcPid > 0 {
    let appEl = AXUIElementCreateApplication(calcPid)
    for label in ["4", "+", "5", "="] {
        if let b = findLabel(appEl, label, 0) {
            let e = AXUIElementPerformAction(b, kAXPressAction as CFString)
            log("STEP calc_click: \(e.rawValue == 0 ? "OK" : "FAIL") label=\(label) error=\(e.rawValue)")
            Thread.sleep(forTimeInterval: 0.4)
        } else {
            log("STEP calc_click: FAIL label=\(label) not found")
        }
    }
    var result = ""
    let wins = (value(appEl, kAXWindowsAttribute as String) as? [AXUIElement]) ?? []
    if let win = wins.first {
        if let st = findRole(win, "AXStaticText", 0) {
            result = attrString(st, kAXValueAttribute as String) ?? ""
        }
    }
    log("STEP calc_result: OK text=\(result)")
}

log("=== done ===")
