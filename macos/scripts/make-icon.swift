// Draws the Bounty mark (server/src/bounty/static/icon.svg) as an .iconset: swift make-icon.swift <out.iconset>
import AppKit

let out = URL(fileURLWithPath: CommandLine.arguments[1])
try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)

func draw(_ px: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                               bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(px) / 512
    // macOS icons sit inside a 10% margin (824 of 1024).
    let inset: CGFloat = 50 * s
    let box = NSRect(x: inset, y: inset, width: CGFloat(px) - 2 * inset, height: CGFloat(px) - 2 * inset)
    let k = box.width / 512
    NSColor(red: 0x14 / 255, green: 0x16 / 255, blue: 0x1c / 255, alpha: 1).setFill()
    NSBezierPath(roundedRect: box, xRadius: 112 * k, yRadius: 112 * k).fill()
    func diamond(_ top: CGFloat, _ right: CGFloat, _ bottom: CGFloat, _ left: CGFloat) -> NSBezierPath {
        let p = NSBezierPath()
        let x = { (v: CGFloat) in box.minX + v * k }
        let y = { (v: CGFloat) in box.maxY - v * k }  // svg y runs down
        p.move(to: NSPoint(x: x(256), y: y(top)))
        p.line(to: NSPoint(x: x(right), y: y(256)))
        p.line(to: NSPoint(x: x(256), y: y(bottom)))
        p.line(to: NSPoint(x: x(left), y: y(256)))
        p.close()
        return p
    }
    NSColor(red: 0xe8 / 255, green: 0xa3 / 255, blue: 0x3a / 255, alpha: 1).setFill()
    diamond(92, 404, 420, 108).fill()
    NSColor(red: 0x14 / 255, green: 0x16 / 255, blue: 0x1c / 255, alpha: 0.25).setFill()
    diamond(160, 340, 352, 172).fill()
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

for size in [16, 32, 128, 256, 512] {
    try! draw(size).write(to: out.appendingPathComponent("icon_\(size)x\(size).png"))
    try! draw(size * 2).write(to: out.appendingPathComponent("icon_\(size)x\(size)@2x.png"))
}
