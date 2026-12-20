// overlay.swift - always-on-top subtitle bar. Drag it anywhere (the spot is remembered); the corner button collapses it to a
// small pill, and clicking the pill expands it again. Reads JSON lines on stdin:
// {"lines":[{"orig":"...","zh":"...","fin":true}, ...]}   up to 4 finished sentences (oldest first), then optionally the
// sentence still being spoken (fin=false, original only). The newest finished sentence is full size; older ones are smaller
// and dimmed, so the eye lands on the latest subtitle while the ones before it stay readable for context.
import Cocoa

struct Line: Decodable { let orig: String; let zh: String?; let fin: Bool }
struct State: Decodable { let lines: [Line] }

var widthFrac: CGFloat = 0.72, bottom: CGFloat = 130, hideAfter: Double = 12, zhSize: CGFloat = 26, origSize: CGFloat = 17
let maxLines = 5, olderScale: CGFloat = 0.82, olderAlpha: CGFloat = 0.6
var snapshotPath: String? = nil
if let i = CommandLine.arguments.firstIndex(of: "--snapshot"), i + 1 < CommandLine.arguments.count { snapshotPath = CommandLine.arguments[i + 1] }
var a = Array(CommandLine.arguments.dropFirst()).filter { $0 != "--snapshot" && $0 != snapshotPath }
while let k = a.first {
    a.removeFirst()
    guard let v = a.first, let d = Double(v) else { continue }
    a.removeFirst()
    switch k {
    case "--width": widthFrac = CGFloat(d)
    case "--bottom": bottom = CGFloat(d)
    case "--hide": hideAfter = d
    case "--zh-size": zhSize = CGFloat(d)
    case "--orig-size": origSize = CGFloat(d)
    default: break
    }
}

/// Draws an SF Symbol in a soft circle; clicks fire even though the panel never becomes key or activates the app.
final class IconButton: NSView {
    var onClick: (() -> Void)?
    let img = NSImageView()
    init(symbol: String, size: CGFloat) {
        super.init(frame: NSRect(x: 0, y: 0, width: size, height: size))
        wantsLayer = true
        layer?.cornerRadius = size / 2
        layer?.backgroundColor = NSColor(white: 1, alpha: 0.16).cgColor
        img.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: size * 0.48, weight: .semibold))
        img.contentTintColor = .white
        img.translatesAutoresizingMaskIntoConstraints = false
        addSubview(img)
        translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            widthAnchor.constraint(equalToConstant: size), heightAnchor.constraint(equalToConstant: size),
            img.centerXAnchor.constraint(equalTo: centerXAnchor), img.centerYAnchor.constraint(equalTo: centerYAnchor),
        ])
    }
    required init?(coder: NSCoder) { fatalError() }
    func setSymbol(_ name: String) {
        img.image = NSImage(systemSymbolName: name, accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: frame.width * 0.48, weight: .semibold))
    }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event: NSEvent) { layer?.backgroundColor = NSColor(white: 1, alpha: 0.3).cgColor }
    override func mouseUp(with event: NSEvent) {
        layer?.backgroundColor = NSColor(white: 1, alpha: 0.16).cgColor
        if bounds.contains(convert(event.locationInWindow, from: nil)) { onClick?() }
    }
}

/// The bar's background: drags the whole panel, reports a plain click (no drag), and shows the controls on hover.
final class DragView: NSView {
    var onMoved: (() -> Void)?, onClick: (() -> Void)?, onHover: ((Bool) -> Void)?
    private var start = NSPoint.zero, origin = NSPoint.zero, moved = false
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func hitTest(_ p: NSPoint) -> NSView? {
        guard let v = super.hitTest(p) else { return nil }
        var x: NSView? = v
        while let c = x { if c is IconButton { return c }; x = c.superview }
        return self   // text labels shouldn't swallow the drag
    }
    override func mouseDown(with event: NSEvent) {
        start = NSEvent.mouseLocation; origin = window?.frame.origin ?? .zero; moved = false
        NSCursor.closedHand.set()
    }
    override func mouseDragged(with event: NSEvent) {
        let m = NSEvent.mouseLocation, dx = m.x - start.x, dy = m.y - start.y
        if abs(dx) + abs(dy) > 3 { moved = true }
        if moved { window?.setFrameOrigin(NSPoint(x: origin.x + dx, y: origin.y + dy)) }
    }
    override func mouseUp(with event: NSEvent) {
        NSCursor.openHand.set()
        if moved { onMoved?() } else { onClick?() }
    }
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self))
    }
    override func mouseEntered(with event: NSEvent) { NSCursor.openHand.set(); onHover?(true) }
    override func mouseExited(with event: NSEvent) { NSCursor.arrow.set(); onHover?(false) }
}

final class Controller {
    let panel: NSPanel
    let stack = NSStackView()
    let bg = DragView()
    let toggle = IconButton(symbol: "minus", size: 22)
    let pillIcon = NSImageView()
    var hideTimer: Timer?
    var last: State? = nil
    let defs = UserDefaults.standard
    var collapsed: Bool { didSet { defs.set(collapsed, forKey: "collapsed") } }
    /// Bottom-centre of the bar in screen coordinates; the bar grows upward from here and the pill sits on it.
    var anchor: NSPoint
    let pillSize = NSSize(width: 46, height: 34)
    init() {
        let scr = NSScreen.main ?? NSScreen.screens[0]
        collapsed = snapshotPath == nil && defs.bool(forKey: "collapsed")
        anchor = NSPoint(x: scr.frame.midX, y: scr.frame.minY + bottom)
        if let a = defs.array(forKey: "anchor") as? [Double], a.count == 2 {
            let p = NSPoint(x: a[0], y: a[1])
            if NSScreen.screens.contains(where: { $0.frame.insetBy(dx: 20, dy: 20).contains(p) }) { anchor = p }
        }
        let w = scr.frame.width * widthFrac
        panel = NSPanel(contentRect: NSRect(x: anchor.x - w / 2, y: anchor.y, width: w, height: 80),
                        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.level = .screenSaver
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.ignoresMouseEvents = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        bg.wantsLayer = true
        bg.layer?.backgroundColor = NSColor(white: 0, alpha: 0.68).cgColor
        bg.layer?.cornerRadius = 12
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 8
        stack.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(stack)
        bg.addSubview(toggle)
        pillIcon.image = NSImage(systemSymbolName: "captions.bubble.fill", accessibilityDescription: "Show subtitles")?
            .withSymbolConfiguration(.init(pointSize: 17, weight: .regular))
        pillIcon.contentTintColor = .white
        pillIcon.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(pillIcon)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: bg.leadingAnchor, constant: 34),
            stack.trailingAnchor.constraint(equalTo: bg.trailingAnchor, constant: -34),
            stack.topAnchor.constraint(equalTo: bg.topAnchor, constant: 10),
            stack.bottomAnchor.constraint(equalTo: bg.bottomAnchor, constant: -10),
            toggle.topAnchor.constraint(equalTo: bg.topAnchor, constant: 6),
            toggle.trailingAnchor.constraint(equalTo: bg.trailingAnchor, constant: -6),
            pillIcon.centerXAnchor.constraint(equalTo: bg.centerXAnchor),
            pillIcon.centerYAnchor.constraint(equalTo: bg.centerYAnchor),
        ])
        toggle.alphaValue = 0.35
        toggle.toolTip = "Collapse"
        toggle.onClick = { [weak self] in self?.setCollapsed(true) }
        bg.onHover = { [weak self] on in
            guard let self = self, !self.collapsed else { return }
            NSAnimationContext.runAnimationGroup { $0.duration = 0.15; self.toggle.animator().alphaValue = on ? 1 : 0.35 }
            if on { self.hideTimer?.invalidate() } else { self.armHide() }   // don't vanish under the pointer
        }
        bg.onClick = { [weak self] in if self?.collapsed == true { self?.setCollapsed(false) } }
        bg.onMoved = { [weak self] in
            guard let self = self else { return }
            let f = self.panel.frame
            self.anchor = NSPoint(x: f.midX, y: f.minY)
            self.defs.set([Double(self.anchor.x), Double(self.anchor.y)], forKey: "anchor")
        }
        panel.contentView = bg
    }
    func setCollapsed(_ c: Bool) {
        collapsed = c
        toggle.alphaValue = 0.35
        render()
    }
    func label(_ l: Line, dim: Bool, width: CGFloat) -> NSTextField {
        let ps = NSMutableParagraphStyle(); ps.alignment = .center
        let alpha: CGFloat = dim ? olderAlpha : 1.0, scale: CGFloat = dim ? olderScale : 1.0
        let out = NSMutableAttributedString()
        let font = NSFont.systemFont(ofSize: origSize * scale)
        // one style for the original, whether the line is still being spoken or finished: the line just grows in place and its
        // translation appears below it when done (a separate grey "in progress" style confused people in meetings)
        let oc = NSColor(red: 1, green: 0.92, blue: 0.3, alpha: alpha)
        out.append(NSAttributedString(string: l.orig, attributes: [.font: font, .foregroundColor: oc, .paragraphStyle: ps]))
        if let zh = l.zh, !zh.isEmpty {
            out.append(NSAttributedString(string: "\n" + zh, attributes: [
                .font: NSFont.boldSystemFont(ofSize: zhSize * scale), .foregroundColor: NSColor(white: 1, alpha: alpha), .paragraphStyle: ps]))
        }
        let t = NSTextField(labelWithAttributedString: out)
        t.lineBreakMode = .byWordWrapping
        t.maximumNumberOfLines = 0
        t.preferredMaxLayoutWidth = width - 68
        t.alignment = .center
        return t
    }
    /// Keep the frame on the screen it's on, so a remembered spot never leaves the bar off-screen.
    func clamp(_ r: NSRect) -> NSRect {
        let vf = (NSScreen.screens.first { $0.frame.contains(anchor) } ?? NSScreen.main ?? NSScreen.screens[0]).visibleFrame
        var r = r
        r.origin.x = min(max(r.minX, vf.minX), vf.maxX - r.width)
        r.origin.y = min(max(r.minY, vf.minY), vf.maxY - r.height)
        return r
    }
    func armHide() {
        hideTimer?.invalidate()
        guard !collapsed else { return }   // the pill stays so the bar can always be brought back
        hideTimer = Timer.scheduledTimer(withTimeInterval: hideAfter, repeats: false) { [weak self] _ in self?.panel.orderOut(nil) }
    }
    func update(_ s: State) { last = s; render() }
    func render() {
        guard let s = last else { return }
        stack.arrangedSubviews.forEach { stack.removeArrangedSubview($0); $0.removeFromSuperview() }
        if collapsed {
            stack.isHidden = true; toggle.isHidden = true; pillIcon.isHidden = false
            bg.layer?.cornerRadius = pillSize.height / 2
            bg.toolTip = "Show subtitles"
            panel.setFrame(clamp(NSRect(x: anchor.x - pillSize.width / 2, y: anchor.y, width: pillSize.width, height: pillSize.height)), display: true)
            panel.orderFrontRegardless()
            hideTimer?.invalidate()
            return
        }
        stack.isHidden = false; toggle.isHidden = false; pillIcon.isHidden = true
        bg.layer?.cornerRadius = 12
        bg.toolTip = nil
        let scr = NSScreen.screens.first { $0.frame.contains(anchor) } ?? NSScreen.main ?? NSScreen.screens[0]
        let w = scr.frame.width * widthFrac
        let lines = Array(s.lines.suffix(maxLines))
        if lines.isEmpty { panel.orderOut(nil); return }
        let newest = lines.lastIndex(where: { $0.fin }) ?? -1
        for (i, l) in lines.enumerated() {
            stack.addArrangedSubview(label(l, dim: l.fin && i != newest, width: w))
        }
        bg.layoutSubtreeIfNeeded()
        let h = max(stack.fittingSize.height + 20, 34)
        panel.setFrame(clamp(NSRect(x: anchor.x - w / 2, y: anchor.y, width: w, height: h)), display: true)
        if let p = snapshotPath {
            let rep = bg.bitmapImageRepForCachingDisplay(in: bg.bounds)!
            bg.cacheDisplay(in: bg.bounds, to: rep)
            let img = NSImage(size: bg.bounds.size)
            img.lockFocus()
            NSColor(calibratedWhite: 0.12, alpha: 1).setFill(); NSRect(origin: .zero, size: bg.bounds.size).fill()
            rep.draw(in: NSRect(origin: .zero, size: bg.bounds.size))
            img.unlockFocus()
            if let tiff = img.tiffRepresentation, let r = NSBitmapImageRep(data: tiff), let png = r.representation(using: .png, properties: [:]) {
                try? png.write(to: URL(fileURLWithPath: p))
            }
            exit(0)
        }
        panel.orderFrontRegardless()
        armHide()
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let ctl = Controller()
let dec = JSONDecoder()

DispatchQueue.global().async {
    var buf = Data()
    let inp = FileHandle.standardInput
    while true {
        let d = inp.availableData
        if d.isEmpty { exit(0) }
        buf.append(d)
        while let nl = buf.firstIndex(of: 10) {
            let line = buf.subdata(in: buf.startIndex..<nl)
            buf.removeSubrange(buf.startIndex...nl)
            if let st = try? dec.decode(State.self, from: line) {
                DispatchQueue.main.async { ctl.update(st) }
            }
        }
    }
}
app.run()
