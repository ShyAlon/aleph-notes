import AppKit
import PDFKit
import CoreGraphics
let folder=URL(fileURLWithPath:CommandLine.arguments[1]);try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:true)
let image=NSImage(size:NSSize(width:800,height:600));image.lockFocus()
NSColor.white.setFill();NSBezierPath(rect:NSRect(x:0,y:0,width:800,height:600)).fill()
let attributes:[NSAttributedString.Key:Any]=[.font:NSFont.systemFont(ofSize:40),.foregroundColor:NSColor.black]
("Surface energy and nucleation" as NSString).draw(at:NSPoint(x:30,y:450),withAttributes:attributes)
("אנרגיה חופשית" as NSString).draw(at:NSPoint(x:330,y:320),withAttributes:attributes)
("שיווי משקל" as NSString).draw(at:NSPoint(x:330,y:210),withAttributes:attributes)
image.unlockFocus()
let bitmap=NSBitmapImageRep(data:image.tiffRepresentation!)!
try bitmap.representation(using:.png,properties:[:])!.write(to:folder.appendingPathComponent("bilingual.png"))
let doc=PDFDocument();doc.insert(PDFPage(image:image)!,at:0);doc.write(to:folder.appendingPathComponent("scanned.pdf"))
let output=folder.appendingPathComponent("mixed.pdf")
var box=CGRect(x:0,y:0,width:800,height:800)
let context=CGContext(output as CFURL,mediaBox:&box,nil)!
context.beginPDFPage(nil)
let graphics=NSGraphicsContext(cgContext:context,flipped:false);NSGraphicsContext.saveGraphicsState();NSGraphicsContext.current=graphics
NSColor.white.setFill();NSBezierPath(rect:NSRect(x:0,y:0,width:800,height:800)).fill()
let text="Selectable English lecture notes about chemical reactions, surface energy, nucleation and equilibrium."
(text as NSString).draw(in:NSRect(x:25,y:650,width:750,height:120),withAttributes:[.font:NSFont.systemFont(ofSize:22),.foregroundColor:NSColor.black])
image.draw(in:NSRect(x:0,y:0,width:800,height:600))
NSGraphicsContext.restoreGraphicsState();context.endPDFPage();context.closePDF()
print(folder.path)
