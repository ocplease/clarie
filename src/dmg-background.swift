// Draws the background of the Clarie.dmg window (used by package.sh).
//   swift src/dmg-background.swift <out.png> <scale: 1|2>
// The layout constants must match the icon positions in package.sh (dmgbuild settings).
import AppKit

let W: CGFloat = 660, H: CGFloat = 420
let appX: CGFloat = 180, appsX: CGFloat = 480, iconY: CGFloat = 210     // icon centers, Finder coordinates (top-left origin)

let args = CommandLine.arguments
let out = args.count > 1 ? args[1] : "dmg-background.png"
let scale = CGFloat(args.count > 2 ? Double(args[2]) ?? 1 : 1)

func rgb(_ hex: UInt32, _ a: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 0xff) / 255, green: CGFloat(hex >> 8 & 0xff) / 255, blue: CGFloat(hex & 0xff) / 255, alpha: a)
}
let bg = rgb(0xf6f6f0), ink = rgb(0x252525), mut = rgb(0x686864), mut2 = rgb(0x9a9a94), line = rgb(0xddddd5), acc = rgb(0x4f6b10)

let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(W * scale), pixelsHigh: Int(H * scale), bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
rep.size = NSSize(width: W, height: H)                                   // points; pixel size carries the @2x detail
let ctx = NSGraphicsContext(bitmapImageRep: rep)!
NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx.cgContext, flipped: true)
let cg = ctx.cgContext
cg.translateBy(x: 0, y: H); cg.scaleBy(x: 1, y: -1)                       // top-left origin, like Finder

// background with a faint warm glow at the top
bg.setFill(); NSRect(x: 0, y: 0, width: W, height: H).fill()
let glow = NSGradient(colors: [rgb(0xeef2dd, 0.9), rgb(0xf6f6f0, 0)])!
glow.draw(fromCenter: NSPoint(x: W / 2, y: -40), radius: 0, toCenter: NSPoint(x: W / 2, y: -40), radius: 360, options: [])

func text(_ s: String, _ font: NSFont, _ color: NSColor, y: CGFloat, kern: CGFloat = 0) {
    let p = NSMutableParagraphStyle(); p.alignment = .center
    let a: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: color, .paragraphStyle: p, .kern: kern]
    let h = (s as NSString).size(withAttributes: a).height
    (s as NSString).draw(in: NSRect(x: 0, y: y - h / 2, width: W, height: h + 4), withAttributes: a)
}
func serif(_ size: CGFloat) -> NSFont {
    let d = NSFont.systemFont(ofSize: size).fontDescriptor.withDesign(.serif) ?? NSFont.systemFont(ofSize: size).fontDescriptor
    return NSFont(descriptor: d, size: size) ?? NSFont.systemFont(ofSize: size)
}

text("Install Clarie", serif(30), ink, y: 62, kern: -0.6)
text("Drag Clarie into your Applications folder", NSFont.systemFont(ofSize: 14), mut, y: 96)

// soft cards behind the two icons (Finder draws the icon and its label on top)
for x in [appX, appsX] {
    let r = NSRect(x: x - 82, y: iconY - 74, width: 164, height: 164)
    let path = NSBezierPath(roundedRect: r, xRadius: 26, yRadius: 26)
    NSGraphicsContext.saveGraphicsState()
    let sh = NSShadow(); sh.shadowColor = rgb(0x000000, 0.06); sh.shadowBlurRadius = 18; sh.shadowOffset = NSSize(width: 0, height: 6)
    sh.set(); NSColor.white.setFill(); path.fill()
    NSGraphicsContext.restoreGraphicsState()
    line.setStroke(); path.lineWidth = 1; path.stroke()
}

// arrow from the app to Applications
let y0 = iconY, xa = appX + 100, xb = appsX - 100
let shaft = NSBezierPath(); shaft.move(to: NSPoint(x: xa, y: y0)); shaft.line(to: NSPoint(x: xb - 6, y: y0))
shaft.lineWidth = 3; shaft.lineCapStyle = .round; shaft.setLineDash([2, 9], count: 2, phase: 0)
acc.setStroke(); shaft.stroke()
let head = NSBezierPath(); head.move(to: NSPoint(x: xb - 14, y: y0 - 11)); head.line(to: NSPoint(x: xb, y: y0)); head.line(to: NSPoint(x: xb - 14, y: y0 + 11))
head.lineWidth = 3.2; head.lineCapStyle = .round; head.lineJoinStyle = .round; head.stroke()

text("拖到「应用程序」即可安装  ·  アプリケーションへドラッグしてインストール", NSFont.systemFont(ofSize: 12), mut2, y: 352)
text("First launch: System Settings → Privacy & Security → Open Anyway", NSFont.systemFont(ofSize: 11), mut2, y: 380)

NSGraphicsContext.current = nil
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("wrote \(out) (\(rep.pixelsWide)×\(rep.pixelsHigh))")
