import Cocoa
import WebKit
import Security
import CryptoKit

let port = 8765
/// Per-launch secret for the local API (backend/server.py): the backend answers only requests that carry it, so other programs
/// on this Mac (and web pages, through DNS rebinding) can't use it. The web view gets it once, in the first URL.
let apiToken: String = {
    var b = [UInt8](repeating: 0, count: 32)
    _ = SecRandomCopyBytes(kSecRandomDefault, b.count, &b)
    return b.map { String(format: "%02x", $0) }.joined()
}()
func hmacHex(_ key: String, _ msg: String) -> String {
    let mac = HMAC<SHA256>.authenticationCode(for: Data(msg.utf8), using: SymmetricKey(data: Data(key.utf8)))
    return mac.map { String(format: "%02x", $0) }.joined()
}
/// A request to the local API, with the token.
func apiRequest(_ path: String, timeout: TimeInterval = 1) -> URLRequest {
    var req = URLRequest(url: URL(string: "http://127.0.0.1:\(port)\(path)")!); req.timeoutInterval = timeout
    req.setValue(apiToken, forHTTPHeaderField: "X-Clarie-Token")
    return req
}
/// Packaged app (made by package.sh): backend, helpers and a private Python live in Contents/Resources.
/// Development build: the repo next to Clarie.app (or ~/project/...) with its .venv.
let bundledDir = (Bundle.main.resourcePath ?? "") + "/app"
let bundledPython = (Bundle.main.resourcePath ?? "") + "/python/bin/python3"
let isPackaged = FileManager.default.fileExists(atPath: bundledDir + "/backend/server.py") && FileManager.default.isExecutableFile(atPath: bundledPython)
let projectDir: String = {
    if isPackaged { return bundledDir }
    let fm = FileManager.default
    let beside = (Bundle.main.bundlePath as NSString).deletingLastPathComponent
    for c in [beside, NSHomeDirectory() + "/project/MeetingPilot", NSHomeDirectory() + "/project/Clarie"] where fm.fileExists(atPath: c + "/backend/server.py") { return c }
    return beside
}()
let pythonPath = isPackaged ? bundledPython : projectDir + "/.venv/bin/python"

/// In-app hot updates (backend/updater.py) unpack a newer backend + dashboard here, leaving the signed bundle untouched.
/// It is used only while it matches this bundle's native shell and is newer than what the bundle carries; otherwise it is stale.
let patchDir = NSHomeDirectory() + "/Library/Application Support/Clarie/patch"
/// A plain file (not a link, fifo or device: reading a fifo would hang the launch).
func isPlainFile(_ path: String) -> Bool {
    (try? FileManager.default.attributesOfItem(atPath: path))?[.type] as? FileAttributeType == .typeRegular   // doesn't follow links
}
func versionInfo(_ dir: String) -> (build: Int, shell: String)? {
    guard isPlainFile(dir + "/version.json"), let d = FileManager.default.contents(atPath: dir + "/version.json"),
          let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return nil }
    return ((j["build"] as? NSNumber)?.intValue ?? 0, j["shell"] as? String ?? "")
}
/// The patch folder holds exactly a signed hot patch (backend/updsig.py, run from the bundle, never the patch's own copy). Any
/// program the user runs can write that folder, and whatever is there would run with Clarie's screen and microphone permissions.
func patchIsSigned() -> Bool {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: bundledPython)
    p.arguments = ["-I", bundledDir + "/backend/updsig.py", "--check-patch", patchDir, bundledDir]
    let err = Pipe(), exited = DispatchSemaphore(value: 0), read = DispatchSemaphore(value: 0)
    p.standardOutput = FileHandle.nullDevice; p.standardError = err
    p.terminationHandler = { _ in exited.signal() }
    do { try p.run() } catch { NSLog("Clarie: hot patch check failed: %@", error.localizedDescription); return false }
    var out = Data()
    DispatchQueue.global().async { out = err.fileHandleForReading.readDataToEndOfFile(); read.signal() }
    if exited.wait(timeout: .now() + 30) == .timedOut {      // the check reads a few MB; anything slower is stuck: don't hang the launch
        p.terminate(); NSLog("Clarie: hot patch check timed out"); return false
    }
    _ = read.wait(timeout: .now() + 2)
    let why = String(decoding: out, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    if p.terminationStatus != 0 { NSLog("Clarie: %@", why.isEmpty ? "hot patch refused (exit \(p.terminationStatus))" : why) }   // the patch is deleted next
    return p.terminationStatus == 0
}
/// Directory the backend runs from: the hot patch when it applies, else the bundle (packaged) or the repo (dev).
func backendDir() -> String {
    guard isPackaged else { return projectDir }
    let fm = FileManager.default
    if let p = versionInfo(patchDir), let b = versionInfo(bundledDir) {
        if p.shell == b.shell && p.build > b.build && fm.fileExists(atPath: patchDir + "/backend/server.py") && patchIsSigned() { return patchDir }
        try? fm.removeItem(atPath: patchDir)      // older than the bundle (e.g. after a full update), built for another shell, or not signed
    } else if (try? fm.attributesOfItem(atPath: patchDir + "/version.json")) != nil && !isPlainFile(patchDir + "/version.json") {
        try? fm.removeItem(atPath: patchDir)      // a link or fifo where version.json should be
    }
    return bundledDir
}

/// The launch screen shown while the backend starts (and while an update installs): a still placeholder in the dashboard's
/// layout (sidebar with the name, gray bars where the page will be), no animation, so the dashboard simply takes its place.
/// Colors follow the dashboard (light and dark). The caption, if any, sits at the bottom.
func splashHTML(_ caption: String = "") -> String {
    let logo = FileManager.default.contents(atPath: backendDir() + "/web/logo.png").map { "<img src='data:image/png;base64,\($0.base64EncodedString())' alt=''>" } ?? ""
    return """
    <!doctype html><html><head><meta charset='utf-8'><style>
    :root{--bg:#f6f6f0;--side:#efefe8;--card:#fff;--line:#ddddd5;--ph:#e6e6df;--ink:#252525;--mut:#686864}
    @media(prefers-color-scheme:dark){:root{--bg:#1b1b19;--side:#151513;--card:#242422;--line:#353531;--ph:#2e2e2b;--ink:#ecece6;--mut:#a3a39b}}
    *{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);overflow:hidden;user-select:none;-webkit-user-select:none;cursor:default}
    body{display:flex;font:13px -apple-system,"PingFang SC",sans-serif;color:var(--ink)}
    aside{width:232px;flex:none;background:var(--side);border-right:.5px solid var(--line);padding:30px 18px 0}
    .brand{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:600;letter-spacing:.2px;height:34px;margin-bottom:14px}
    .brand img{width:28px;height:28px;object-fit:contain}
    main{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;padding:64px 28px 0}
    .pg{width:100%;max-width:860px}
    i{display:block;height:11px;border-radius:6px;background:var(--ph)}
    aside i{height:12px;margin:14px 8px}
    .h{height:24px;width:34%;border-radius:8px;margin:18px 0 26px}
    .card{background:var(--card);border:.5px solid var(--line);border-radius:16px;padding:20px 22px 8px;margin-bottom:22px}
    .card i{margin:0 0 14px}
    .row{display:flex;align-items:center;gap:14px;padding:10px 0}.row b{width:36px;height:36px;border-radius:10px;background:var(--ph);flex:none}.row div{flex:1}.row div i+i{margin-top:8px;height:9px}
    .cap{position:fixed;left:232px;right:0;bottom:22px;text-align:center;color:var(--mut)}
    </style></head><body>
    <aside><div class='brand'>\(logo)<span>Clarie</span></div><i style='width:70%'></i><i style='width:55%'></i><i style='width:62%'></i></aside>
    <main><div class='pg'><i class='h'></i>
    <div class='card'><i style='width:22%;height:13px;margin-bottom:20px'></i><i style='width:86%'></i><i style='width:72%'></i><i style='width:80%'></i></div>
    <i style='width:12%;margin:4px 0 6px'></i>
    <div class='row'><b></b><div><i style='width:46%'></i><i style='width:24%'></i></div></div>
    <div class='row'><b></b><div><i style='width:38%'></i><i style='width:20%'></i></div></div>
    <div class='row'><b></b><div><i style='width:52%'></i><i style='width:28%'></i></div></div>
    </div></main>
    <div class='cap'>\(caption)</div></body></html>
    """
}

/// A plain message in the launch screen's style, for when Clarie can't start. Details stay in the log.
func messageHTML(_ text: String) -> String {
    return "<!doctype html><html><head><meta charset='utf-8'><style>:root{--bg:#f6f6f0;--ink:#252525}@media(prefers-color-scheme:dark){:root{--bg:#1b1b19;--ink:#ecece6}}"
        + "html,body{margin:0;height:100%;background:var(--bg)}body{display:flex;align-items:center;justify-content:center;font:15px -apple-system,'PingFang SC',sans-serif;color:var(--ink)}</style></head>"
        + "<body>\(text)</body></html>"
}

enum Keychain {
    static func get(_ k: String) -> String {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "MeetingPilot",
                                kSecAttrAccount as String: k, kSecReturnData as String: true]
        var r: AnyObject?
        if SecItemCopyMatching(q as CFDictionary, &r) == errSecSuccess, let d = r as? Data { return String(data: d, encoding: .utf8) ?? "" }
        return ""
    }
    static func set(_ k: String, _ v: String) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "MeetingPilot", kSecAttrAccount as String: k]
        SecItemDelete(base as CFDictionary)
        if !v.isEmpty { var a = base; a[kSecValueData as String] = v.data(using: .utf8)!; SecItemAdd(a as CFDictionary, nil) }
    }
}

/// Invisible strip at the top of the window that moves it like a title bar would.
final class DragStrip: NSView {
    override var mouseDownCanMoveWindow: Bool { true }
    override func mouseDown(with e: NSEvent) {
        if e.clickCount == 2 { window?.zoom(nil) } else { window?.performDrag(with: e) }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var backend: Process?
    var log: FileHandle?

    func applicationDidFinishLaunching(_ n: Notification) {
        NSApp.setActivationPolicy(.regular)
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "settings")
        cfg.userContentController.add(self, name: "relaunch")
        cfg.userContentController.add(self, name: "update")
        // the video player's fullscreen button uses the HTML fullscreen API, which WKWebView keeps off unless asked
        if #available(macOS 12.3, *) { cfg.preferences.isElementFullscreenEnabled = true }
        web = WKWebView(frame: .zero, configuration: cfg)
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1360, height: 880), styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        // no title bar: the page runs to the top edge, only the traffic lights stay
        window.titlebarAppearsTransparent = true; window.titleVisibility = .hidden
        window.title = "Clarie"; window.setFrameAutosaveName("MeetingPilotMain")
        // below this the sidebar + pages (plan comparison, meeting detail) get cramped; a saved smaller frame is grown back
        let minContent = NSSize(width: 960, height: 600)
        window.contentMinSize = minContent
        let cur = window.contentRect(forFrameRect: window.frame).size
        if cur.width < minContent.width || cur.height < minContent.height {
            window.setContentSize(NSSize(width: max(cur.width, minContent.width), height: max(cur.height, minContent.height)))
        }
        window.isReleasedWhenClosed = false      // closing hides it: Clarie keeps running to notice meetings (backend/detect.py)
        // the web view fills the window; a thin strip along the top keeps the window draggable (and double-click zooms)
        let root = NSView(); window.contentView = root
        web.translatesAutoresizingMaskIntoConstraints = false; root.addSubview(web)
        let drag = DragStrip(); drag.translatesAutoresizingMaskIntoConstraints = false; root.addSubview(drag)
        NSLayoutConstraint.activate([web.leadingAnchor.constraint(equalTo: root.leadingAnchor), web.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                                     web.topAnchor.constraint(equalTo: root.topAnchor), web.bottomAnchor.constraint(equalTo: root.bottomAnchor),
                                     drag.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 80), drag.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                                     drag.topAnchor.constraint(equalTo: root.topAnchor), drag.heightAnchor.constraint(equalToConstant: 28)])
        window.center()
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        web.loadHTMLString(splashHTML(), baseURL: nil)
        startBackend()
    }

    func startBackend() {
        if let b = backend, b.isRunning { b.terminate(); b.waitUntilExit() }
        let p = Process()
        if isPackaged { clearQuarantine() }
        let dir = backendDir()
        p.executableURL = URL(fileURLWithPath: pythonPath)
        p.arguments = [dir + "/backend/server.py"]
        p.currentDirectoryURL = URL(fileURLWithPath: dir + "/backend")
        var env = ProcessInfo.processInfo.environment
        env["MP_PORT"] = String(port); env["PYTHONUNBUFFERED"] = "1"; env["MP_TOKEN"] = apiToken
        if isPackaged { env["MP_BIN"] = bundledDir + "/bin"; env["MP_APP_BUNDLE"] = Bundle.main.bundlePath; env["MP_BUNDLE_DIR"] = bundledDir }   // native helpers and update keys always come from the bundle
        if isPackaged { env["PYTHONDONTWRITEBYTECODE"] = "1"; env["PYTHONNOUSERSITE"] = "1"; env.removeValue(forKey: "PYTHONPATH"); env.removeValue(forKey: "PYTHONHOME"); env.removeValue(forKey: "PYTHONPYCACHEPREFIX") }   // a cache prefix is read even with DONTWRITEBYTECODE
        let url = Keychain.get("gateway_url"), tok = Keychain.get("gateway_token"), key = Keychain.get("api_key")
        if !url.isEmpty && !tok.isEmpty { env["ANTHROPIC_BEDROCK_BASE_URL"] = url; env["AWS_BEARER_TOKEN_BEDROCK"] = tok }
        if !key.isEmpty { env["ANTHROPIC_API_KEY"] = key }
        let logPath = NSHomeDirectory() + "/MeetingPilot-Data/backend.log"
        try? FileManager.default.createDirectory(atPath: NSHomeDirectory() + "/MeetingPilot-Data", withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: logPath, contents: nil)
        log = FileHandle(forWritingAtPath: logPath); p.standardOutput = log; p.standardError = log
        p.environment = env
        do { try p.run(); backend = p } catch {
            NSLog("Clarie backend failed to start: %@ (%@)", error.localizedDescription, dir)
            web.loadHTMLString(messageHTML("Clarie 启动失败,请退出后重新打开"), baseURL: nil); return
        }
        waitReady(tries: 0)
    }

    /// A downloaded app carries the quarantine flag on every file; once the user has opened Clarie,
    /// drop it from the bundled Python and helpers so macOS doesn't stop them one by one. Best effort.
    func clearQuarantine() {
        let x = Process()
        x.executableURL = URL(fileURLWithPath: "/usr/bin/xattr")
        x.arguments = ["-dr", "com.apple.quarantine", Bundle.main.bundlePath]
        x.standardError = FileHandle.nullDevice
        try? x.run(); x.waitUntilExit()
    }

    /// Wait for the backend, and make sure the server on the port is the one started here (it proves it knows the token by
    /// answering a fresh nonce) before the web view, and the sign-in with it, goes there.
    func waitReady(tries: Int) {
        let nonce = UUID().uuidString
        var req = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/ping?n=\(nonce)")!); req.timeoutInterval = 1
        URLSession.shared.dataTask(with: req) { d, resp, _ in
            var ours = false
            if (resp as? HTTPURLResponse)?.statusCode == 200, let d = d,
               let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any], let mac = j["mac"] as? String {
                ours = mac == hmacHex(apiToken, nonce)
            }
            DispatchQueue.main.async {
                if ours { self.web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/?t=\(apiToken)")!)) }
                else if tries < 60 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitReady(tries: tries + 1) } }
                else { self.web.loadHTMLString(messageHTML("Clarie 启动失败,请退出后重新打开"), baseURL: nil) }
            }
        }.resume()
    }

    // settings from the dashboard -> Keychain -> restart backend with the new credentials
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        if m.name == "relaunch" { relaunch(); return }
        if m.name == "update" {      // backend/updater.py finished: "reload" = hot patch installed, "quit" = new app staged (the swap script reopens it)
            if m.body as? String == "reload" {
                web.loadHTMLString(splashHTML("正在更新…"), baseURL: nil)
                startBackend()
            } else if m.body as? String == "quit" { NSApp.terminate(nil) }
            return
        }
        guard m.name == "settings", let d = m.body as? [String: String] else { return }
        if let v = d["gateway_url"], !v.isEmpty { Keychain.set("gateway_url", v) }
        if let v = d["token"], !v.isEmpty { Keychain.set("gateway_token", v) }
        if let v = d["api_key"], !v.isEmpty { Keychain.set("api_key", v) }
        startBackend()
    }

    /// "Quit & Reopen" after the user grants Screen & System Audio Recording (macOS only applies it to a fresh process).
    func relaunch() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "sleep 1; /usr/bin/open \"$0\"", Bundle.main.bundlePath]
        try? p.run()
        NSApp.terminate(nil)
    }

    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.runModal(); completionHandler()
    }
    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message; a.addButton(withTitle: "确定"); a.addButton(withTitle: "取消"); completionHandler(a.runModal() == .alertFirstButtonReturn)
    }

    func recordingActive() -> Bool {
        var active = false
        let sem = DispatchSemaphore(value: 0)
        URLSession.shared.dataTask(with: apiRequest("/api/state")) { d, _, _ in
            if let d = d, let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any], j["live_sid"] is String { active = true }
            sem.signal()
        }.resume(); _ = sem.wait(timeout: .now() + 1.5)
        return active
    }

    func applicationShouldTerminate(_ s: NSApplication) -> NSApplication.TerminateReply {
        if recordingActive() {
            let a = NSAlert(); a.messageText = "正在录制中,退出会中断本次录制。"; a.informativeText = "建议先在窗口里点「停止录制」。仍要退出吗?"
            a.addButton(withTitle: "取消"); a.addButton(withTitle: "仍然退出")
            if a.runModal() == .alertFirstButtonReturn { return .terminateCancel }
        }
        if let b = backend, b.isRunning { b.terminate(); b.waitUntilExit() }
        return .terminateNow
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { false }
    /// Dock icon, or the backend running `open` on the app (a detected meeting whose window needs picking): show the window.
    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true); return true
    }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "退出 Clarie", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let fileItem = NSMenuItem(); main.addItem(fileItem)
        let file = NSMenu(title: "文件"); fileItem.submenu = file
        file.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "编辑"); editItem.submenu = edit
        edit.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
