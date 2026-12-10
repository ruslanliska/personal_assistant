import AppKit
import CoreGraphics
import CoreImage
import Foundation
import Vision

struct ScreenSnapshot: Sendable {
    let appName: String
    let windowTitle: String
    let ocrText: String
    let jpegBase64: String?
    let frameHash: String
}

final class VisionOCRService {
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private let workQueue = DispatchQueue(label: "brain.copilot.vision-ocr", qos: .utility)
    private var lastHash: UInt64 = 0
    private var lastEmitTime: Date = .distantPast
    private var isProcessing = false

    func processFrame(
        pixelBuffer: CVPixelBuffer,
        completion: @escaping @Sendable (ScreenSnapshot) -> Void
    ) {
        workQueue.async { [weak self] in
            guard let self, !self.isProcessing else { return }
            self.isProcessing = true
            defer { self.isProcessing = false }

            let ciImage = CIImage(cvPixelBuffer: pixelBuffer)
            let extent = ciImage.extent
            guard extent.width > 0, extent.height > 0 else { return }

            // Downscale for fast perceptual hashing + compact low-latency JPEG payload
            let maxWidth: CGFloat = 960
            let scale = min(1.0, maxWidth / extent.width)
            let scaledImage = scale < 1.0
                ? ciImage.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
                : ciImage

            guard let cgImage = self.ciContext.createCGImage(scaledImage, from: scaledImage.extent) else {
                return
            }

            let hash = self.computeDifferenceHash(cgImage: cgImage)
            let hamming = (hash ^ self.lastHash).nonzeroBitCount
            let elapsed = Date().timeIntervalSince(self.lastEmitTime)

            // Skip static frames unless >= 4 hash bits changed or 15s refresh elapsed
            if self.lastHash != 0 && hamming < 4 && elapsed < 15.0 {
                return
            }

            self.lastHash = hash
            self.lastEmitTime = Date()

            let ocrText = self.recognizeText(cgImage: cgImage)
            let jpegBase64 = self.encodeJPEG(cgImage: cgImage, quality: 0.55)
            let (appName, windowTitle) = self.activeWindowMetadata()

            let snapshot = ScreenSnapshot(
                appName: appName,
                windowTitle: windowTitle,
                ocrText: ocrText,
                jpegBase64: jpegBase64,
                frameHash: String(format: "%016llx", hash)
            )
            completion(snapshot)
        }
    }

    private func recognizeText(cgImage: CGImage) -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = true

        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        do {
            try handler.perform([request])
            let observations = request.results ?? []
            let lines = observations.compactMap { $0.topCandidates(1).first?.string }
            return lines.joined(separator: "\n")
        } catch {
            return ""
        }
    }

    private func encodeJPEG(cgImage: CGImage, quality: CGFloat) -> String? {
        let bitmap = NSBitmapImageRep(cgImage: cgImage)
        guard let data = bitmap.representation(using: .jpeg, properties: [.compressionFactor: quality]) else {
            return nil
        }
        return data.base64EncodedString()
    }

    private func computeDifferenceHash(cgImage: CGImage) -> UInt64 {
        let width = 9
        let height = 8
        var pixels = [UInt8](repeating: 0, count: width * height)
        guard let ctx = CGContext(
            data: &pixels,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: width,
            space: CGColorSpaceCreateDeviceGray(),
            bitmapInfo: CGImageAlphaInfo.none.rawValue
        ) else {
            return 0
        }
        ctx.interpolationQuality = .low
        ctx.draw(cgImage, in: CGRect(x: 0, y: 0, width: width, height: height))

        var hash: UInt64 = 0
        var bit: UInt64 = 1
        for y in 0..<height {
            let rowStart = y * width
            for x in 0..<8 {
                if pixels[rowStart + x] > pixels[rowStart + x + 1] {
                    hash |= bit
                }
                bit <<= 1
            }
        }
        return hash
    }

    private func activeWindowMetadata() -> (String, String) {
        let frontApp = NSWorkspace.shared.frontmostApplication
        let appName = frontApp?.localizedName ?? ""
        let pid = frontApp?.processIdentifier ?? -1

        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]]
        else {
            return (appName, "")
        }

        for entry in list {
            let ownerPid = (entry[kCGWindowOwnerPID as String] as? Int32) ?? -1
            let layer = (entry[kCGWindowLayer as String] as? Int) ?? 0
            if ownerPid == pid && layer == 0 {
                if let title = entry[kCGWindowName as String] as? String, !title.isEmpty {
                    return (appName, title)
                }
            }
        }
        return (appName, "")
    }
}
