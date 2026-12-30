import AppKit
for n in [16,32,128,256,512]{
 for f in [1,2] {
 let w=n*f
 let img=NSImage(size:NSSize(width:w,height:w))
 img.lockFocus()
 let context=NSGraphicsContext.current!.cgContext
 context.scaleBy(x:CGFloat(w)/1024,y:CGFloat(w)/1024)
 let path=NSBezierPath(roundedRect:NSRect(x:74,y:74,width:876,height:876),xRadius:205,yRadius:205)
 NSGradient(starting:NSColor(srgbRed:0.04,green:0.23,blue:0.25,alpha:1),ending:NSColor(srgbRed:0.03,green:0.57,blue:0.49,alpha:1))!.draw(in:path,angle:65)
 let p=NSBezierPath();p.move(to:NSPoint(x:192,y:481))
 for (x,y) in [(335,481),(445,724),(563,300),(681,565),(832,565)]{p.line(to:NSPoint(x:x,y:y))}
 p.lineWidth=74;p.lineJoinStyle = .round;p.lineCapStyle = .round
 NSColor(srgbRed:0.78,green:1,blue:0.93,alpha:1).setStroke();p.stroke()
 img.unlockFocus()
 let t=img.tiffRepresentation!
 let buf=NSBitmapImageRep(data:t)!.representation(using:.png,properties:[:])!
 try! buf.write(to:URL(fileURLWithPath:"FlowLens.iconset/icon_\(n)x\(n)"+(f==2 ? "@2x":"")+".png"))
 }
}
