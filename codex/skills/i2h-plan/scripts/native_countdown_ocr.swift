import Foundation
import ImageIO
import Vision

do {
    for path in CommandLine.arguments.dropFirst() {
        let url = URL(fileURLWithPath: path)
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
        let readings = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        let data = try JSONSerialization.data(withJSONObject: readings)
        print(String(decoding: data, as: UTF8.self))
    }
} catch {
    FileHandle.standardError.write(Data("Native clock OCR failed: \(error)\n".utf8))
    exit(1)
}
