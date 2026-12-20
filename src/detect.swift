// detect.swift - meeting detection + the small "Meeting detected" bar (bin/detect, run by backend/detect.py).
//
// How it notices a meeting: Zoom, Teams, Meet in a browser, FaceTime, Slack huddles... all open the microphone. CoreAudio
// lists the processes that are capturing audio (macOS 14.2+: kAudioHardwarePropertyProcessObjectList with
// kAudioProcessPropertyIsRunningInput), so we poll that list, resolve each process to the app it belongs to (a browser's
// helper process -> the browser, avconferenced -> FaceTime) and report changes. No permission is needed for this.
//
// stdout (one JSON object per line):
//   {"ev":"mic","precise":true,"any":true,"apps":[{"bundle":"us.zoom.xos","name":"zoom.us","path":"/Applications/zoom.us.app"}],
//    "front":{...frontmost app...}}
//   {"ev":"click","action":"primary"|"secondary"|"timeout","tag":"..."}   the user answered the bar (timeout: nobody did)
//   {"ev":"calendar","status":"granted"|"denied"|"unknown"|"restricted"|"writeonly","events":[{"id","title","start","end",
//    "location","url","notes","calendar","color","attendees","organizer"}]}   timed events from 3 h ago to 36 h ahead
// stdin (one JSON object per line):
//   {"cmd":"show","tag":"start","title":"...","sub":"...","primary":"...","secondary":"...","brand":"/…/web/logo.png","timeout":30}
//      secondary goes in the chevron menu; timeout (seconds, optional) runs the countdown line and answers "timeout" when it ends
//   {"cmd":"hide"}
//   {"cmd":"cal_request"}      ask for Calendar access (the system prompt; the only thing that triggers it)
//
// Calendar: EventKit reads the macOS Calendar database, which includes the Google, Exchange/Outlook, iCloud, Feishu/DingTalk
// (CalDAV)... accounts added in System Settings > Internet Accounts. The events feed meeting reminders (backend/detect.py).
import Cocoa
import CoreAudio
import Darwin
import EventKit

setvbuf(stdout, nil, _IOLBF, 0)
let me = getpid()

func out(_ obj: [String: Any]) {
    guard let d = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: d, encoding: .utf8) else { return }
    print(s); fflush(stdout)
}

// ------------------------------------------------------------------ CoreAudio: who is using the microphone
func addr(_ sel: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
}

func u32(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector) -> UInt32? {
    var a = addr(sel), v: UInt32 = 0, size = UInt32(MemoryLayout<UInt32>.size)
    return AudioObjectGetPropertyData(obj, &a, 0, nil, &size, &v) == noErr ? v : nil
}

/// Is the default input device capturing for anyone? (works on every macOS version, but doesn't say who)
func micRunningSomewhere() -> Bool {
    guard let dev = u32(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice), dev != 0 else { return false }
    return (u32(AudioObjectID(dev), kAudioDevicePropertyDeviceIsRunningSomewhere) ?? 0) != 0
}

/// PIDs (and CoreAudio bundle ids) of processes capturing audio input. nil = this macOS can't tell (before 14.2).
func inputProcesses() -> [(pid: pid_t, bundle: String)]? {
    guard #available(macOS 14.2, *) else { return nil }
    let sys = AudioObjectID(kAudioObjectSystemObject)
    var a = addr(kAudioHardwarePropertyProcessObjectList), size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(sys, &a, 0, nil, &size) == noErr else { return nil }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard !ids.isEmpty, AudioObjectGetPropertyData(sys, &a, 0, nil, &size, &ids) == noErr else { return [] }
    var res = [(pid: pid_t, bundle: String)]()
    for id in ids {
        guard (u32(id, kAudioProcessPropertyIsRunningInput) ?? 0) != 0 else { continue }
        var pa = addr(kAudioProcessPropertyPID), pid: pid_t = 0, ps = UInt32(MemoryLayout<pid_t>.size)
        guard AudioObjectGetPropertyData(id, &pa, 0, nil, &ps, &pid) == noErr, pid > 0, pid != me else { continue }
        var ba = addr(kAudioProcessPropertyBundleID), ref: Unmanaged<CFString>? = nil, bs = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        var bundle = ""
        if AudioObjectGetPropertyData(id, &ba, 0, nil, &bs, &ref) == noErr, let r = ref { bundle = r.takeRetainedValue() as String }
        res.append((pid, bundle))
    }
    return res
}

func procName(_ pid: pid_t) -> String {
    var buf = [CChar](repeating: 0, count: 4096)
    guard proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 else { return "" }
    return (String(cString: buf) as NSString).lastPathComponent
}

func appInfo(_ a: NSRunningApplication) -> [String: Any] {
    ["bundle": a.bundleIdentifier ?? "", "name": a.localizedName ?? "", "path": a.bundleURL?.path ?? "", "pid": Int(a.processIdentifier)]
}

func running(_ bundle: String) -> NSRunningApplication? { NSRunningApplication.runningApplications(withBundleIdentifier: bundle).first }

/// The app a capturing process belongs to: itself if it's a regular app, its parent app for helper processes
/// ("com.google.Chrome.helper" -> Chrome), Safari for WebKit's media process, FaceTime for calls. nil = a system service
/// (Siri, dictation...) or Clarie itself, which we never report.
func owningApp(pid: pid_t, bundle: String) -> NSRunningApplication? {
    let apps = NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }
    if let a = apps.first(where: { $0.processIdentifier == pid }) { return a }
    let b = bundle.isEmpty ? (NSRunningApplication(processIdentifier: pid)?.bundleIdentifier ?? "") : bundle
    if !b.isEmpty, let a = apps.filter({ let ab = $0.bundleIdentifier ?? "~"; return b.hasPrefix(ab + ".") }).max(by: { ($0.bundleIdentifier ?? "").count < ($1.bundleIdentifier ?? "").count }) {
        return a
    }
    if b.hasPrefix("com.apple.WebKit") { return running("com.apple.Safari") }
    let name = procName(pid)
    if name == "avconferenced" || b == "com.apple.avconferenced" { return running("com.apple.FaceTime") }
    // Electron/Chromium helpers without a bundle id of their own: walk up to the parent app's process
    var ppid = pid
    for _ in 0..<4 {
        var info = proc_bsdinfo()
        guard proc_pidinfo(ppid, PROC_PIDTBSDINFO, 0, &info, Int32(MemoryLayout<proc_bsdinfo>.size)) > 0 else { break }
        ppid = pid_t(info.pbi_ppid)
        if ppid <= 1 { break }
        if let a = apps.first(where: { $0.processIdentifier == ppid }) { return a }
    }
    return nil
}

var lastReport = ""
func poll() {
    let mine = Bundle.main.bundleIdentifier ?? "local.meetingpilot"
    let procs = inputProcesses()
    var apps = [[String: Any]](), seen = Set<String>()
    for p in procs ?? [] {
        guard let a = owningApp(pid: p.pid, bundle: p.bundle), let b = a.bundleIdentifier, b != mine, b != "local.meetingpilot", !seen.contains(b) else { continue }
        seen.insert(b); apps.append(appInfo(a))
    }
    apps.sort { ($0["bundle"] as? String ?? "") < ($1["bundle"] as? String ?? "") }
    let any = procs.map { !$0.isEmpty } ?? micRunningSomewhere()
    var msg: [String: Any] = ["ev": "mic", "precise": procs != nil, "any": any, "apps": apps]
    if procs == nil, let f = NSWorkspace.shared.frontmostApplication { msg["front"] = appInfo(f) }
    // report changes only (the frontmost app matters only when we can't tell who is capturing)
    var key = msg; key.removeValue(forKey: "front")
    if procs == nil, any { key["front"] = (msg["front"] as? [String: Any])?["bundle"] }
    let k = (try? JSONSerialization.data(withJSONObject: key, options: .sortedKeys)).flatMap { String(data: $0, encoding: .utf8) } ?? ""
    if k != lastReport { lastReport = k; out(msg) }
}

// ------------------------------------------------------------------ calendar
final class Cal {
    var store = EKEventStore()
    var last = "", lastStatus = ""
    let iso = ISO8601DateFormatter()
    init() {
        NotificationCenter.default.addObserver(forName: .EKEventStoreChanged, object: nil, queue: .main) { [weak self] _ in self?.report() }
    }
    /// EKAuthorizationStatus by raw value: 3 = full access (macOS 14+; "authorized" before), 4 = write only.
    func status() -> String {
        switch EKEventStore.authorizationStatus(for: .event).rawValue {
        case 3: return "granted"
        case 4: return "writeonly"
        case 2: return "denied"
        case 1: return "restricted"
        default: return "unknown"
        }
    }
    func request() {
        let done: (Bool, Error?) -> Void = { _, _ in DispatchQueue.main.async { self.store = EKEventStore(); self.last = ""; self.report() } }
        if #available(macOS 14.0, *) { store.requestFullAccessToEvents(completion: done) }
        else { store.requestAccess(to: .event, completion: done) }
    }
    func hex(_ c: NSColor?) -> String {
        guard let c = c?.usingColorSpace(.sRGB) else { return "" }
        return String(format: "#%02x%02x%02x", Int(c.redComponent * 255), Int(c.greenComponent * 255), Int(c.blueComponent * 255))
    }
    func report() {
        let st = status()
        if st == "granted" && lastStatus != "granted" && !lastStatus.isEmpty { store = EKEventStore() }   // granted meanwhile: a fresh store sees the events
        lastStatus = st
        var rows = [[String: Any]]()
        if st == "granted" {
            let now = Date()
            let pred = store.predicateForEvents(withStart: now.addingTimeInterval(-3 * 3600), end: now.addingTimeInterval(36 * 3600), calendars: nil)
            for e in store.events(matching: pred) where !e.isAllDay && e.status != .canceled {
                let people = e.attendees ?? []
                if let me = people.first(where: { $0.isCurrentUser }), me.participantStatus == .declined { continue }
                guard let start = e.startDate, let end = e.endDate else { continue }
                // occurrences of a repeating event share eventIdentifier: add the start time
                rows.append(["id": "\(e.eventIdentifier ?? e.calendarItemIdentifier)@\(Int(start.timeIntervalSince1970))",
                             "title": e.title ?? "", "start": iso.string(from: start), "end": iso.string(from: end),
                             "location": e.location ?? "", "url": e.url?.absoluteString ?? "", "notes": String((e.notes ?? "").prefix(4000)),
                             "calendar": e.calendar?.title ?? "", "color": hex(e.calendar?.color),
                             "attendees": people.filter { !$0.isCurrentUser }.count, "organizer": e.organizer?.name ?? ""])
            }
        }
        let msg: [String: Any] = ["ev": "calendar", "status": st, "events": rows]
        let k = (try? JSONSerialization.data(withJSONObject: msg, options: .sortedKeys)).flatMap { String(data: $0, encoding: .utf8) } ?? ""
        if k != last { last = k; out(msg) }
    }
}

// ------------------------------------------------------------------ the bar
// A white card at the top right: title + subtitle on the left, a split button on the right ([Clarie icon  Start recording | ⌄],
// the chevron opening the other choices), and a thin line along the bottom that runs down while the bar waits for an answer
// (only when the backend gives a timeout; hovering pauses it). Clicks work although the panel never becomes key or activates
// Clarie (Zoom keeps the focus).

/// Light/dark colors for the bar, resolved for the view's current appearance.
func barColor(_ light: UInt32, _ dark: UInt32, _ v: NSView) -> CGColor {
    let isDark = v.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
    let x = isDark ? dark : light
    return NSColor(srgbRed: CGFloat((x >> 16) & 255) / 255, green: CGFloat((x >> 8) & 255) / 255, blue: CGFloat(x & 255) / 255, alpha: 1).cgColor
}

/// One clickable part of the split button: hover tint, click on release inside.
final class Hit: NSView {
    var onClick: (() -> Void)?
    var onHover: ((Bool) -> Void)?
    var hover = false { didSet { paint() } }
    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true; translatesAutoresizingMaskIntoConstraints = false
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self))
    }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidChangeEffectiveAppearance() { paint() }
    func paint() { layer?.backgroundColor = hover ? barColor(0xF2F2EE, 0x383835, self) : NSColor.clear.cgColor }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseEntered(with event: NSEvent) { hover = true; onHover?(true) }
    override func mouseExited(with event: NSEvent) { hover = false; onHover?(false) }
    override func mouseUp(with event: NSEvent) { if bounds.contains(convert(event.locationInWindow, from: nil)) { onClick?() } }
}

/// [icon  label | ⌄] in one rounded, outlined box. The chevron part only exists when there is a menu.
final class SplitButton: NSView {
    let main = Hit(), more = Hit(), divider = NSView()
    init(icon: NSImage?, title: String, menu: Bool) {
        super.init(frame: .zero)
        wantsLayer = true; translatesAutoresizingMaskIntoConstraints = false
        layer?.cornerRadius = 12; layer?.borderWidth = 1; layer?.masksToBounds = true
        let img = NSImageView(); img.image = icon; img.imageScaling = .scaleProportionallyUpOrDown
        img.wantsLayer = true; img.layer?.cornerRadius = 5; img.layer?.masksToBounds = true
        img.translatesAutoresizingMaskIntoConstraints = false
        let label = NSTextField(labelWithString: title)
        label.font = .systemFont(ofSize: 14, weight: .medium); label.textColor = .labelColor; label.lineBreakMode = .byTruncatingTail
        label.translatesAutoresizingMaskIntoConstraints = false
        main.addSubview(img); main.addSubview(label); addSubview(main)
        var cs = [heightAnchor.constraint(equalToConstant: 40),
                  main.leadingAnchor.constraint(equalTo: leadingAnchor), main.topAnchor.constraint(equalTo: topAnchor), main.bottomAnchor.constraint(equalTo: bottomAnchor),
                  img.leadingAnchor.constraint(equalTo: main.leadingAnchor, constant: 10), img.centerYAnchor.constraint(equalTo: main.centerYAnchor),
                  img.widthAnchor.constraint(equalToConstant: 22), img.heightAnchor.constraint(equalToConstant: 22),
                  label.leadingAnchor.constraint(equalTo: img.trailingAnchor, constant: 9), label.centerYAnchor.constraint(equalTo: main.centerYAnchor),
                  label.trailingAnchor.constraint(equalTo: main.trailingAnchor, constant: -14)]
        if menu {
            divider.wantsLayer = true; divider.translatesAutoresizingMaskIntoConstraints = false
            let chev = NSImageView()
            chev.image = NSImage(systemSymbolName: "chevron.down", accessibilityDescription: nil)?
                .withSymbolConfiguration(.init(pointSize: 11, weight: .semibold))
            chev.contentTintColor = .labelColor; chev.translatesAutoresizingMaskIntoConstraints = false
            more.addSubview(chev); addSubview(divider); addSubview(more)
            cs += [divider.leadingAnchor.constraint(equalTo: main.trailingAnchor), divider.widthAnchor.constraint(equalToConstant: 1),
                   divider.topAnchor.constraint(equalTo: topAnchor), divider.bottomAnchor.constraint(equalTo: bottomAnchor),
                   more.leadingAnchor.constraint(equalTo: divider.trailingAnchor), more.trailingAnchor.constraint(equalTo: trailingAnchor),
                   more.topAnchor.constraint(equalTo: topAnchor), more.bottomAnchor.constraint(equalTo: bottomAnchor),
                   more.widthAnchor.constraint(equalToConstant: 38),
                   chev.centerXAnchor.constraint(equalTo: more.centerXAnchor), chev.centerYAnchor.constraint(equalTo: more.centerYAnchor)]
        } else {
            cs.append(main.trailingAnchor.constraint(equalTo: trailingAnchor))
        }
        NSLayoutConstraint.activate(cs)
        paint()
    }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidChangeEffectiveAppearance() { paint() }
    func paint() {
        layer?.backgroundColor = barColor(0xFFFFFF, 0x2C2C2A, self)
        layer?.borderColor = barColor(0xE2E2DC, 0x45453F, self)
        divider.layer?.backgroundColor = barColor(0xE2E2DC, 0x45453F, self)
    }
}

/// The card itself: rounded, white (dark gray in dark mode), hairline border, the countdown line along the bottom edge.
final class Card: NSView {
    let line = CALayer()
    var onHover: ((Bool) -> Void)?
    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        layer?.cornerRadius = 18; layer?.masksToBounds = true; layer?.borderWidth = 0.5
        line.anchorPoint = .zero; layer?.addSublayer(line)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self))
        paint()
    }
    required init?(coder: NSCoder) { fatalError() }
    override func viewDidChangeEffectiveAppearance() { paint() }
    func paint() {
        layer?.backgroundColor = barColor(0xFFFFFF, 0x242422, self)
        layer?.borderColor = barColor(0xDADAD3, 0x3A3A36, self)
        line.backgroundColor = barColor(0xB9B9B3, 0x6A6A64, self)
    }
    /// fraction of the countdown left (nil: no countdown, no line)
    func progress(_ f: CGFloat?) {
        CATransaction.begin(); CATransaction.setDisableActions(true)
        line.isHidden = f == nil
        line.frame = NSRect(x: 0, y: 0, width: bounds.width * max(0, min(1, f ?? 0)), height: 3)
        CATransaction.commit()
    }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseEntered(with event: NSEvent) { onHover?(true) }
    override func mouseExited(with event: NSEvent) { onHover?(false) }
}

/// Runs a closure from an NSMenuItem.
final class MenuAction: NSObject {
    let run: () -> Void
    init(_ run: @escaping () -> Void) { self.run = run }
    @objc func fire() { run() }
}

final class Bar {
    let panel: NSPanel
    let card = Card()
    var tag = ""
    var secondary = ""
    // countdown: total seconds, seconds left, paused while the mouse is over the bar or its menu is open
    var total: Double = 0, left: Double = 0, hovering = false, menuOpen = false
    var timer: Timer?
    var actions: [MenuAction] = []
    init() {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 400, height: 72), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        panel.isFloatingPanel = true; panel.level = .statusBar; panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        panel.backgroundColor = .clear; panel.isOpaque = false; panel.hasShadow = true
        panel.isMovableByWindowBackground = true
        panel.contentView = card
        card.onHover = { [weak self] on in self?.hovering = on }
    }
    func show(_ c: [String: Any]) {
        tag = c["tag"] as? String ?? ""
        secondary = c["secondary"] as? String ?? ""
        card.subviews.forEach { $0.removeFromSuperview() }
        let title = NSTextField(labelWithString: c["title"] as? String ?? "")
        title.font = .systemFont(ofSize: 15, weight: .semibold); title.textColor = .labelColor; title.lineBreakMode = .byTruncatingTail
        let sub = NSTextField(labelWithString: c["sub"] as? String ?? "")
        sub.font = .systemFont(ofSize: 13.5); sub.textColor = .secondaryLabelColor; sub.lineBreakMode = .byTruncatingTail
        let texts = NSStackView(views: [title, sub]); texts.orientation = .vertical; texts.alignment = .leading; texts.spacing = 1
        texts.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        texts.translatesAutoresizingMaskIntoConstraints = false
        // the button carries Clarie's icon (web/logo.png, or an app bundle / executable path)
        let brand = c["brand"] as? String ?? ""
        let icon: NSImage? = brand.isEmpty ? NSImage(named: NSImage.applicationIconName)
            : brand.lowercased().hasSuffix(".png") ? NSImage(contentsOfFile: brand) : NSWorkspace.shared.icon(forFile: brand)
        let btn = SplitButton(icon: icon, title: c["primary"] as? String ?? "OK", menu: !secondary.isEmpty)
        btn.main.onClick = { [weak self] in self?.answer("primary") }
        btn.more.onClick = { [weak self, weak btn] in if let b = btn { self?.openMenu(b.more) } }
        card.addSubview(texts); card.addSubview(btn)
        NSLayoutConstraint.activate([texts.leadingAnchor.constraint(equalTo: card.leadingAnchor, constant: 22),
                                     texts.centerYAnchor.constraint(equalTo: card.centerYAnchor),
                                     texts.widthAnchor.constraint(lessThanOrEqualToConstant: 280),
                                     btn.leadingAnchor.constraint(greaterThanOrEqualTo: texts.trailingAnchor, constant: 24),
                                     btn.trailingAnchor.constraint(equalTo: card.trailingAnchor, constant: -12),
                                     btn.centerYAnchor.constraint(equalTo: card.centerYAnchor)])
        card.layoutSubtreeIfNeeded()
        let w = min(max(22 + texts.fittingSize.width + 24 + btn.fittingSize.width + 12, 380), 620), h: CGFloat = 64
        // top right of the screen with the mouse, just under the menu bar (where macOS shows notifications)
        let scr = NSScreen.screens.first { NSMouseInRect(NSEvent.mouseLocation, $0.frame, false) } ?? NSScreen.main ?? NSScreen.screens[0]
        let vf = scr.visibleFrame
        let end = NSRect(x: vf.maxX - w - 14, y: vf.maxY - h - 10, width: w, height: h)
        let wasVisible = panel.isVisible
        panel.setFrame(wasVisible ? end : end.offsetBy(dx: 24, dy: 0), display: true)
        if !wasVisible { panel.alphaValue = 0 }
        panel.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.22; ctx.timingFunction = CAMediaTimingFunction(name: .easeOut)
            panel.animator().setFrame(end, display: true); panel.animator().alphaValue = 1
        }
        // countdown: the bar answers "timeout" by itself when nobody clicks (the backend treats it like the secondary choice)
        timer?.invalidate(); timer = nil
        total = (c["timeout"] as? NSNumber)?.doubleValue ?? 0; left = total
        card.layoutSubtreeIfNeeded()
        card.progress(total > 0 ? 1 : nil)
        if total > 0 {
            let step = 1.0 / 30
            let t = Timer(timeInterval: step, repeats: true) { [weak self] _ in
                guard let s = self, s.total > 0 else { return }
                if s.hovering || s.menuOpen { return }
                s.left -= step
                s.card.progress(CGFloat(s.left / s.total))
                if s.left <= 0 { s.answer("timeout") }
            }
            RunLoop.main.add(t, forMode: .common); timer = t
        }
        NSSound(named: "Tink")?.play()
    }
    func openMenu(_ anchor: NSView) {
        let m = NSMenu(); m.autoenablesItems = false
        let a = MenuAction { [weak self] in self?.answer("secondary") }
        actions = [a]
        let it = NSMenuItem(title: secondary, action: #selector(MenuAction.fire), keyEquivalent: ""); it.target = a
        m.addItem(it)
        menuOpen = true
        m.popUp(positioning: nil, at: NSPoint(x: 0, y: -4), in: anchor)     // blocks until the menu closes
        menuOpen = false
    }
    func hide() {
        timer?.invalidate(); timer = nil
        guard panel.isVisible else { return }
        NSAnimationContext.runAnimationGroup({ ctx in ctx.duration = 0.18; panel.animator().alphaValue = 0 },
                                             completionHandler: { [weak self] in self?.panel.orderOut(nil) })
    }
    func answer(_ action: String) { out(["ev": "click", "action": action, "tag": tag]); hide() }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let bar = Bar()
let cal = Cal()

DispatchQueue.global().async {
    var buf = Data()
    while true {
        let d = FileHandle.standardInput.availableData
        if d.isEmpty { exit(0) }               // the backend went away
        buf.append(d)
        while let nl = buf.firstIndex(of: 10) {
            let line = buf.subdata(in: buf.startIndex..<nl)
            buf.removeSubrange(buf.startIndex...nl)
            guard let c = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
            DispatchQueue.main.async {
                switch c["cmd"] as? String {
                case "show": bar.show(c)
                case "hide": bar.hide()
                case "cal_request": cal.request()
                default: break
                }
            }
        }
    }
}
poll()
cal.report()
Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { _ in poll() }
Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in cal.report() }     // also notices access granted in System Settings
app.run()
