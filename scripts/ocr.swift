// OCR for images and scanned PDFs using macOS Vision (no install). Usage: swift ocr.swift <file>   -> text on stdout, "\u{0C}" between PDF pages
import Foundation
import Vision
import PDFKit
import AppKit

func recognize(_ cg: CGImage) -> String {
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = true
    let h = VNImageRequestHandler(cgImage: cg, options: [:])
    try? h.perform([req])
    let obs = (req.results ?? []).sorted { a, b in
        if abs(a.boundingBox.minY - b.boundingBox.minY) > 0.01 { return a.boundingBox.minY > b.boundingBox.minY }
        return a.boundingBox.minX < b.boundingBox.minX
    }
    return obs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
}

let path = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ""
let url = URL(fileURLWithPath: path)
if path.lowercased().hasSuffix(".pdf"), let doc = PDFDocument(url: url) {
    var pages: [String] = []
    for i in 0..<doc.pageCount {
        guard let page = doc.page(at: i) else { continue }
        let r = page.bounds(for: .mediaBox); let scale: CGFloat = 2.0
        let img = page.thumbnail(of: CGSize(width: r.width * scale, height: r.height * scale), for: .mediaBox)
        if let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) { pages.append(recognize(cg)) } else { pages.append("") }
    }
    print(pages.joined(separator: "\u{0C}"))
} else if let img = NSImage(contentsOf: url), let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) {
    print(recognize(cg))
} else { FileHandle.standardError.write("cannot open file\n".data(using: .utf8)!); exit(2) }
