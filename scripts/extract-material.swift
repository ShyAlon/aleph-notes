import Foundation
import PDFKit
import Vision
import AppKit
import ImageIO
import Darwin

func emit(_ row: [String:Any]) throws {
    let data=try JSONSerialization.data(withJSONObject:row)
    FileHandle.standardOutput.write(data+Data([10]))
}
func normalized(_ text: String) -> String {
    text.folding(options:[.caseInsensitive,.diacriticInsensitive],locale:Locale(identifier:"en_US_POSIX"))
        .components(separatedBy:CharacterSet.alphanumerics.inverted).filter{!$0.isEmpty}.joined(separator:" ")
}
func mergedText(_ native: String,_ recognized: String) -> String {
    var lines=native.components(separatedBy:.newlines).filter{!$0.trimmingCharacters(in:.whitespaces).isEmpty}
    var seen=Set(lines.map(normalized))
    let sourceWords=Set(normalized(native).split(separator:" ").map(String.init))
    for line in recognized.components(separatedBy:.newlines) {
        let key=normalized(line);let words=Set(key.split(separator:" ").map(String.init))
        if key.isEmpty || seen.contains(key) || (!words.isEmpty && words.isSubset(of:sourceWords)) { continue }
        seen.insert(key);lines.append(line)
    }
    return String(lines.joined(separator:"\n").prefix(30000))
}
struct OCR {
    let parent: Int32
    var binary: String? {
        let env=ProcessInfo.processInfo.environment
        return [env["ALEPH_TESSERACT"],"/opt/homebrew/bin/tesseract","/usr/local/bin/tesseract"]
            .compactMap{$0}.first{FileManager.default.isExecutableFile(atPath:$0)}
    }
    var data: URL {
        if let path=ProcessInfo.processInfo.environment["ALEPH_TESSDATA"] { return URL(fileURLWithPath:path) }
        return URL(fileURLWithPath:CommandLine.arguments[0]).standardizedFileURL.deletingLastPathComponent().appendingPathComponent("tessdata")
    }
    var ready: Bool {
        binary != nil && ["heb","eng"].allSatisfy{FileManager.default.fileExists(atPath:data.appendingPathComponent($0+".traineddata").path)}
    }
    func read(_ image: CGImage) throws -> (String,String,String) {
        if !ready {
            let request=VNRecognizeTextRequest();request.recognitionLevel = .accurate
            request.usesLanguageCorrection=false;request.usesCPUOnly=true
            let languages=try request.supportedRecognitionLanguages()
            let chosen=[languages.first{$0.hasPrefix("he")},languages.first{$0.hasPrefix("en")}].compactMap{$0}
            request.recognitionLanguages=chosen
            try VNImageRequestHandler(cgImage:image).perform([request])
            let text=(request.results ?? []).compactMap{$0.topCandidates(1).first}.filter{$0.confidence>=0.55}.map{$0.string}.joined(separator:"\n")
            let warning=chosen.contains{$0.hasPrefix("he")} ? "" : "Hebrew+English image OCR is not configured. Selectable text is preserved; run scripts/setup-ocr.sh, then Read again."
            return (text,warning,"vision")
        }
        let base=ProcessInfo.processInfo.environment["ALEPH_OCR_TEMP_DIR"].map{URL(fileURLWithPath:$0)} ?? FileManager.default.temporaryDirectory
        let folder=base.appendingPathComponent("aleph-ocr-"+UUID().uuidString)
        try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
        defer{try? FileManager.default.removeItem(at:folder)}
        let input=folder.appendingPathComponent("page.png"),output=folder.appendingPathComponent("result")
        let bitmap=NSBitmapImageRep(cgImage:image)
        guard let png=bitmap.representation(using:.png,properties:[:]) else { throw NSError(domain:"OCRImage",code:1) }
        try png.write(to:input)
        let task=Process();task.executableURL=URL(fileURLWithPath:binary!);task.qualityOfService = .utility
        task.arguments=[input.path,output.path,"--tessdata-dir",data.path,"-l","heb+eng","--oem","1","--psm","3"]
        var env=ProcessInfo.processInfo.environment;env["OMP_THREAD_LIMIT"]="1";task.environment=env
        task.standardOutput=FileHandle.nullDevice;task.standardError=FileHandle.nullDevice
        try task.run()
        let deadline=Date().addingTimeInterval(120)
        while task.isRunning {
            if getppid() != parent || Date()>deadline {
                task.terminate();Thread.sleep(forTimeInterval:0.1)
                if task.isRunning { kill(task.processIdentifier,SIGKILL) }
                task.waitUntilExit();throw NSError(domain:"OCRInterrupted",code:1)
            }
            Thread.sleep(forTimeInterval:0.05)
        }
        task.waitUntilExit()
        guard task.terminationStatus==0 else { throw NSError(domain:"TesseractOCR",code:Int(task.terminationStatus)) }
        let text=try String(contentsOf:output.appendingPathExtension("txt"),encoding:.utf8)
        return (text,"","tesseract:heb+eng")
    }
}
func imageFile(_ url: URL) -> CGImage? {
    guard let source=CGImageSourceCreateWithURL(url as CFURL,nil) else { return nil }
    return CGImageSourceCreateThumbnailAtIndex(source,0,[kCGImageSourceCreateThumbnailFromImageAlways:true,kCGImageSourceThumbnailMaxPixelSize:1800,kCGImageSourceCreateThumbnailWithTransform:true] as CFDictionary)
}
func main() throws {
    guard CommandLine.arguments.count>=3 else { throw NSError(domain:"PDFExtractor",code:1) }
    pthread_set_qos_class_self_np(QOS_CLASS_UTILITY,0)
    let url=URL(fileURLWithPath:CommandLine.arguments[1]);let first=Int(CommandLine.arguments[2]) ?? 1
    let parent=CommandLine.arguments.count>3 ? (Int32(CommandLine.arguments[3]) ?? getppid()) : getppid()
    let ocr=OCR(parent:parent)
    if url.pathExtension.lowercased() != "pdf" {
        guard let image=imageFile(url) else { throw NSError(domain:"ImageExtractor",code:1) }
        let (text,warning,engine)=try ocr.read(image)
        try emit(["type":"plan","total":1])
        try emit(["type":"page","page":1,"text":String(text.prefix(30000)),"ocr":true,"warning":warning,"ocr_engine":engine,"extractor_version":2]);return
    }
    guard let document=PDFDocument(url:url),!document.isEncrypted,document.pageCount<=500 else { throw NSError(domain:"PDFExtractor",code:2) }
    try emit(["type":"plan","total":document.pageCount])
    let last=CommandLine.arguments.count>4 ? min(document.pageCount,Int(CommandLine.arguments[4]) ?? document.pageCount) : document.pageCount
    if first>last || last==0 { return }
    for index in max(0,first-1)..<last {
        if getppid() != parent { return }
        try autoreleasepool {
            guard let page=document.page(at:index) else { throw NSError(domain:"PDFPage",code:index+1) }
            let native=page.string ?? "";var text=native,warning="",engine="none",usedOCR=false
            // Mixed slides may have long selectable English text and Hebrew only
            // in an image. Scan every page and merge, rather than choosing a language
            // or discarding native text when OCR returns more characters.
            do {
                let bounds=page.bounds(for:.mediaBox)
                let scale=min(2,1800/max(bounds.width,bounds.height))
                let thumbnail=page.thumbnail(of:NSSize(width:bounds.width*scale,height:bounds.height*scale),for:.mediaBox)
                var rect=CGRect(origin:.zero,size:thumbnail.size)
                guard let image=thumbnail.cgImage(forProposedRect:&rect,context:nil,hints:nil) else { throw NSError(domain:"PageRender",code:1) }
                let (recognized,message,backend)=try ocr.read(image)
                text=mergedText(native,recognized);warning=message;engine=backend;usedOCR=true
            } catch {
                let failure=error as NSError
                warning="Page image OCR failed (\(failure.domain) \(failure.code)); selectable Hebrew/English text was preserved."
            }
            try emit(["type":"page","page":index+1,"text":String(text.prefix(30000)),"ocr":usedOCR,"warning":warning,"ocr_engine":engine,"extractor_version":2])
        }
    }
}
do { try main() } catch {
    FileHandle.standardError.write(Data("Document extraction failed.\n".utf8));exit(1)
}
