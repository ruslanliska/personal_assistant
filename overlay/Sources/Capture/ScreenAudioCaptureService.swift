import AVFoundation
import CoreMedia
import Foundation
import ScreenCaptureKit

enum CaptureAudioChannel: String, Sendable {
    case them
    case me
}

final class ScreenAudioCaptureService: NSObject, SCStreamOutput, SCStreamDelegate {
    private let ocrService = VisionOCRService()
    private let audioQueue = DispatchQueue(label: "brain.copilot.sckit.audio", qos: .userInteractive)
    private let videoQueue = DispatchQueue(label: "brain.copilot.sckit.video", qos: .utility)

    private var stream: SCStream?
    private var micEngine: AVAudioEngine?
    private var micConverter: AVAudioConverter?
    private let targetFormat = AVAudioFormat(
        commonFormat: .pcmFormatInt16,
        sampleRate: 16000,
        channels: 1,
        interleaved: true
    )!

    private var systemAccum = Data()
    private var micAccum = Data()
    private let chunkBytes = 16000 * 2 / 10  // 100ms of 16 kHz mono PCM16 (3,200 bytes) for low latency
    private let accumLock = NSLock()

    var onAudioChunk: (@Sendable (CaptureAudioChannel, Data, Int) -> Void)?
    var onScreenSnapshot: (@Sendable (ScreenSnapshot) -> Void)?
    var onError: (@Sendable (String) -> Void)?

    private(set) var isRunning = false

    func start() async {
        guard !isRunning else { return }

        if !CGPreflightScreenCaptureAccess() {
            _ = CGRequestScreenCaptureAccess()
            onError?("Screen Recording permission required: enable BrainCopilotHUD in System Settings > Privacy & Security > Screen & System Audio Recording, then restart capture.")
            return
        }

        do {
            try await startScreenAndSystemAudio()
            try await startMicrophone()
            isRunning = true
        } catch {
            stop()
            onError?("Capture failed to start: \(error.localizedDescription)")
        }
    }

    func stop() {
        isRunning = false
        if let activeStream = stream {
            stream = nil
            Task {
                try? await activeStream.stopCapture()
            }
        }
        if let engine = micEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            micEngine = nil
            micConverter = nil
        }
        accumLock.lock()
        systemAccum.removeAll(keepingCapacity: false)
        micAccum.removeAll(keepingCapacity: false)
        accumLock.unlock()
    }

    private func startScreenAndSystemAudio() async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = content.displays.first else {
            throw NSError(domain: "BrainCopilot", code: 1, userInfo: [NSLocalizedDescriptionKey: "No active display found"])
        }

        let currentPID = ProcessInfo.processInfo.processIdentifier
        let excludedApps = content.applications.filter { $0.processID == currentPID }
        let filter = SCContentFilter(
            display: display,
            excludingApplications: excludedApps,
            exceptingWindows: []
        )

        let config = SCStreamConfiguration()
        config.width = min(display.width, 1920)
        config.height = min(display.height, 1080)
        config.minimumFrameInterval = CMTime(value: 1, timescale: 1) // 1 fps
        config.queueDepth = 3
        config.showsCursor = false
        config.capturesAudio = true
        config.excludesCurrentProcessAudio = true
        config.sampleRate = 16000
        config.channelCount = 1

        let scStream = SCStream(filter: filter, configuration: config, delegate: self)
        try scStream.addStreamOutput(self, type: .screen, sampleHandlerQueue: videoQueue)
        try scStream.addStreamOutput(self, type: .audio, sampleHandlerQueue: audioQueue)
        try await scStream.startCapture()
        self.stream = scStream
    }

    private func startMicrophone() async throws {
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        if status == .denied || status == .restricted {
            onError?("Microphone permission denied: enable BrainCopilotHUD in System Settings > Privacy & Security > Microphone.")
            return
        }
        if status == .notDetermined {
            let granted = await AVCaptureDevice.requestAccess(for: .audio)
            if !granted {
                onError?("Microphone permission denied: only system audio [Them] will be captured.")
                return
            }
        }

        let engine = AVAudioEngine()
        let inputNode = engine.inputNode
        let inputFormat = inputNode.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            onError?("No active microphone input detected; capturing system audio only.")
            return
        }

        guard let converter = AVAudioConverter(from: inputFormat, to: targetFormat) else {
            onError?("Failed to initialize microphone audio converter.")
            return
        }
        self.micConverter = converter

        inputNode.installTap(onBus: 0, bufferSize: 4096, format: inputFormat) { [weak self] buffer, _ in
            self?.handleMicBuffer(buffer)
        }

        engine.prepare()
        try engine.start()
        self.micEngine = engine
    }

    private func handleMicBuffer(_ inputBuffer: AVAudioPCMBuffer) {
        guard let converter = micConverter else { return }
        let ratio = targetFormat.sampleRate / inputBuffer.format.sampleRate
        let outFrames = AVAudioFrameCount(Double(inputBuffer.frameLength) * ratio) + 32
        guard let outBuffer = AVAudioPCMBuffer(pcmFormat: targetFormat, frameCapacity: outFrames) else {
            return
        }

        var consumed = false
        var convError: NSError?
        converter.convert(to: outBuffer, error: &convError) { _, outStatus in
            if consumed {
                outStatus.pointee = .noDataNow
                return nil
            }
            consumed = true
            outStatus.pointee = .haveData
            return inputBuffer
        }

        guard convError == nil, outBuffer.frameLength > 0, let channelData = outBuffer.int16ChannelData else {
            return
        }
        let byteCount = Int(outBuffer.frameLength) * MemoryLayout<Int16>.size
        let data = Data(bytes: channelData[0], count: byteCount)
        appendAndFlush(channel: .me, data: data)
    }

    // MARK: - SCStreamOutput

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard CMSampleBufferIsValid(sampleBuffer) else { return }

        switch type {
        case .screen:
            guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
            ocrService.processFrame(pixelBuffer: pixelBuffer) { [weak self] snapshot in
                self?.onScreenSnapshot?(snapshot)
            }
        case .audio:
            if let pcm16 = extractSystemAudioPCM16(from: sampleBuffer) {
                appendAndFlush(channel: .them, data: pcm16)
            }
        default:
            break
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        isRunning = false
        onError?("ScreenCaptureKit stream stopped: \(error.localizedDescription)")
    }

    private func extractSystemAudioPCM16(from sampleBuffer: CMSampleBuffer) -> Data? {
        guard let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(formatDesc)
        else {
            return nil
        }
        let asbd = asbdPtr.pointee
        let numFrames = CMSampleBufferGetNumSamples(sampleBuffer)
        guard numFrames > 0 else { return nil }

        // Use CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer so both planar and interleaved SCStream audio work reliably
        var blockBuffer: CMBlockBuffer?
        var neededSize = 0
        CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: &neededSize,
            bufferListOut: nil,
            bufferListSize: 0,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: 0,
            blockBufferOut: nil
        )
        guard neededSize > 0 else { return nil }

        let rawBuf = UnsafeMutableRawPointer.allocate(
            byteCount: neededSize,
            alignment: MemoryLayout<AudioBufferList>.alignment
        )
        defer { rawBuf.deallocate() }
        let ablPtr = rawBuf.bindMemory(to: AudioBufferList.self, capacity: 1)

        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: ablPtr,
            bufferListSize: neededSize,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment,
            blockBufferOut: &blockBuffer
        )
        guard status == noErr else { return nil }

        let buffers = UnsafeMutableAudioBufferListPointer(ablPtr)
        guard !buffers.isEmpty else { return nil }

        let isFloat = (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        let channels = max(1, Int(asbd.mChannelsPerFrame))
        let isNonInterleaved = (asbd.mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0

        var monoFloat = [Float](repeating: 0, count: numFrames)
        if isFloat && asbd.mBitsPerChannel == 32 {
            if isNonInterleaved || buffers.count > 1 {
                let planeCount = buffers.count
                for b in buffers {
                    guard let mData = b.mData else { continue }
                    let count = min(numFrames, Int(b.mDataByteSize) / MemoryLayout<Float>.size)
                    let floats = mData.bindMemory(to: Float.self, capacity: count)
                    for i in 0..<count {
                        monoFloat[i] += floats[i] / Float(planeCount)
                    }
                }
            } else if let mData = buffers[0].mData {
                let floatCount = Int(buffers[0].mDataByteSize) / MemoryLayout<Float>.size
                let floats = mData.bindMemory(to: Float.self, capacity: floatCount)
                let usableFrames = min(numFrames, floatCount / channels)
                for i in 0..<usableFrames {
                    var sum: Float = 0
                    for c in 0..<channels {
                        sum += floats[i * channels + c]
                    }
                    monoFloat[i] = sum / Float(channels)
                }
            }
        } else if asbd.mBitsPerChannel == 16, let mData = buffers[0].mData {
            let intCount = Int(buffers[0].mDataByteSize) / MemoryLayout<Int16>.size
            let ints = mData.bindMemory(to: Int16.self, capacity: intCount)
            let usableFrames = min(numFrames, intCount / channels)
            for i in 0..<usableFrames {
                var sum: Float = 0
                for c in 0..<channels {
                    sum += Float(ints[i * channels + c]) / 32768.0
                }
                monoFloat[i] = sum / Float(channels)
            }
        } else {
            return nil
        }

        // Resample to 16 kHz if macOS delivered another rate (e.g. 48 kHz)
        let srcRate = asbd.mSampleRate > 0 ? asbd.mSampleRate : 16000.0
        let resampled: [Float]
        if abs(srcRate - 16000.0) > 1.0 {
            let outLen = max(1, Int(round(Double(monoFloat.count) * 16000.0 / srcRate)))
            var out = [Float](repeating: 0, count: outLen)
            let scale = Double(monoFloat.count) / Double(outLen)
            for i in 0..<outLen {
                let srcIdx = Double(i) * scale
                let idx0 = min(monoFloat.count - 1, Int(srcIdx))
                let idx1 = min(monoFloat.count - 1, idx0 + 1)
                let frac = Float(srcIdx - Double(idx0))
                out[i] = monoFloat[idx0] * (1.0 - frac) + monoFloat[idx1] * frac
            }
            resampled = out
        } else {
            resampled = monoFloat
        }

        var pcm16 = [Int16](repeating: 0, count: resampled.count)
        for i in 0..<resampled.count {
            let clamped = max(-1.0, min(1.0, resampled[i]))
            pcm16[i] = Int16(clamped * 32767.0)
        }
        return pcm16.withUnsafeBufferPointer { Data(buffer: $0) }
    }

    private func appendAndFlush(channel: CaptureAudioChannel, data: Data) {
        var readyChunks: [Data] = []
        accumLock.lock()
        switch channel {
        case .them:
            systemAccum.append(data)
            while systemAccum.count >= chunkBytes {
                readyChunks.append(systemAccum.prefix(chunkBytes))
                systemAccum.removeFirst(chunkBytes)
            }
        case .me:
            micAccum.append(data)
            while micAccum.count >= chunkBytes {
                readyChunks.append(micAccum.prefix(chunkBytes))
                micAccum.removeFirst(chunkBytes)
            }
        }
        accumLock.unlock()

        for chunk in readyChunks {
            onAudioChunk?(channel, chunk, 16000)
        }
    }
}
