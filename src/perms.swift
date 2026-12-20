// perms: check / request the macOS permissions Clarie needs (used by the onboarding screen).
//   perms status                       -> {"mic": "...", "screen": "...", "speech": "...", "speech_needed": true|false}
//   perms request mic|screen|speech    -> shows the macOS prompt (first time), then prints the status line
//   perms open mic|screen|speech       -> opens the matching pane in System Settings
// States: "granted", "denied", "undetermined" (screen recording can't report "undetermined": it is "granted" or "denied").
// Run as a child of Clarie.app, macOS attributes these permissions to the app.
import AVFoundation
import CoreGraphics
import Foundation
import Speech

func micState() -> String {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: return "granted"
    case .notDetermined: return "undetermined"
    default: return "denied"
    }
}
func speechState() -> String {
    switch SFSpeechRecognizer.authorizationStatus() {
    case .authorized: return "granted"
    case .notDetermined: return "undetermined"
    default: return "denied"
    }
}
func screenState() -> String { CGPreflightScreenCaptureAccess() ? "granted" : "denied" }

/// The macOS 26 SpeechTranscriber needs no permission; only the older SFSpeechRecognizer path does.
func speechNeeded() -> Bool {
    if #available(macOS 26.0, *) { return !SpeechTranscriber.isAvailable }
    return true
}

func printStatus() {
    let d: [String: Any] = ["mic": micState(), "screen": screenState(), "speech": speechState(), "speech_needed": speechNeeded()]
    let j = try! JSONSerialization.data(withJSONObject: d)
    print(String(data: j, encoding: .utf8)!)
}

let pane = ["mic": "Privacy_Microphone", "screen": "Privacy_ScreenCapture", "speech": "Privacy_SpeechRecognition"]
let args = Array(CommandLine.arguments.dropFirst())
let cmd = args.first ?? "status", kind = args.count > 1 ? args[1] : ""

switch cmd {
case "request":
    let sem = DispatchSemaphore(value: 0)
    switch kind {
    case "mic": AVCaptureDevice.requestAccess(for: .audio) { _ in sem.signal() }; _ = sem.wait(timeout: .now() + 120)
    case "speech": SFSpeechRecognizer.requestAuthorization { _ in sem.signal() }; _ = sem.wait(timeout: .now() + 120)
    case "screen": _ = CGRequestScreenCaptureAccess()     // prompts once; afterwards the user must use System Settings
    default: break
    }
    printStatus()
case "open":
    if let p = pane[kind], let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(p)") {
        let t = Process(); t.executableURL = URL(fileURLWithPath: "/usr/bin/open"); t.arguments = [u.absoluteString]; try? t.run(); t.waitUntilExit()
    }
    printStatus()
default:
    printStatus()
}
