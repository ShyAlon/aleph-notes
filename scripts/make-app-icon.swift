import AppKit
let image = NSImage(size: NSSize(width: 1024, height: 1024))
image.lockFocus()
NSColor(calibratedRed: 0.08, green: 0.39, blue: 0.35, alpha: 1).setFill()
NSBezierPath(roundedRect: NSRect(x: 48, y: 48, width: 928, height: 928), xRadius: 210, yRadius: 210).fill()
NSColor.white.setStroke()
let heights: [CGFloat] = [160, 320, 520, 700, 420, 240, 120]
for (index, height) in heights.enumerated() {
    let path = NSBezierPath()
    path.lineWidth = 48
    path.lineCapStyle = .round
    let x = CGFloat(248 + index * 88)
    path.move(to: NSPoint(x: x, y: 512 - height / 2))
    path.line(to: NSPoint(x: x, y: 512 + height / 2))
    path.stroke()
}
image.unlockFocus()
let bitmap = NSBitmapImageRep(data: image.tiffRepresentation!)!
try bitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
