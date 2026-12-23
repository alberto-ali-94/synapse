import AVFoundation

@MainActor
final class VoiceAudio {
    enum Failure: Error { case input, conversion, overflow, output }
    typealias Stream = AsyncThrowingStream<Data, Error>
    private var recorder: AVAudioEngine?
    private var input: Stream.Continuation?
    private var speaker: AVAudioEngine?
    var playbackRate: Float = 1
    private var player: AVAudioPlayerNode?
    private(set) var queued = 0
    private let startupFrames = 7_200 // 300 ms of mono PCM at 24 kHz, as on Mac.
    private var levels: [Double] = []
    private let outputFormat = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1)!
    private let audio = AVAudioSession.sharedInstance()

    func listen() throws -> Stream {
        try audio.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP])
        try audio.setActive(true)
        let engine = AVAudioEngine()
        let node = engine.inputNode
        let format = node.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else { throw Failure.input }
        let (stream, continuation) = Stream.makeStream(bufferingPolicy: .bufferingOldest(24))
        try Self.installInput(node, format: format, target: continuation)
        input = continuation
        recorder = engine
        try engine.start()
        return stream
    }

    // The tap runs on the audio thread, never on the SwiftUI main actor.
    private nonisolated static func installInput(_ node: AVAudioInputNode, format: AVAudioFormat,
                                                target: Stream.Continuation) throws {
        guard let pcm = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000,
                                      channels: 1, interleaved: true),
              let converter = AVAudioConverter(from: format, to: pcm) else { throw Failure.conversion }
        try node.installAudioTap(onBus: 0, bufferSize: 1024, format: format) { input, _ in
            let buffer = AVAudioPCMBuffer(copying: input)
            let count = AVAudioFrameCount(ceil(Double(buffer.frameLength) * 16_000 / format.sampleRate)) + 32
            guard let output = AVAudioPCMBuffer(pcmFormat: pcm, frameCapacity: count) else {
                target.finish(throwing: Failure.conversion)
                return
            }
            var supplied = false
            let status = converter.convert(to: output, error: nil) { _, flag in
                if supplied { flag.pointee = .noDataNow; return nil }
                supplied = true
                flag.pointee = .haveData
                return buffer
            }
            guard status != .error, let samples = output.int16ChannelData?[0] else {
                target.finish(throwing: Failure.conversion)
                return
            }
            if output.frameLength > 0,
               case .dropped = target.yield(Data(bytes: samples, count: Int(output.frameLength) * 2)) {
                target.finish(throwing: Failure.overflow)
            }
        }
    }

    func closeInput() {
        input?.finish()
        input = nil
        recorder?.inputNode.removeTap(onBus: 0)
        recorder?.stop()
        recorder = nil
    }

    func enqueue(_ data: Data, played: @escaping @MainActor (Double) -> Void) throws {
        if player == nil {
            let engine = AVAudioEngine()
            let node = AVAudioPlayerNode()
            engine.attach(node)
            let speed = AVAudioUnitTimePitch()
            speed.rate = playbackRate
            engine.attach(speed)
            try engine.connectNode(node, to: speed, format: outputFormat)
            try engine.connectNode(speed, to: engine.mainMixerNode, format: outputFormat)
            try engine.start()
            player = node
            speaker = engine
        }
        let count = data.count / 2
        guard let player, queued + count <= 24_000 * 180,
              let buffer = AVAudioPCMBuffer(pcmFormat: outputFormat, frameCapacity: AVAudioFrameCount(count)),
              let samples = buffer.floatChannelData?[0] else { throw Failure.output }
        buffer.frameLength = AVAudioFrameCount(count)
        var peak: Float = 0
        data.withUnsafeBytes { bytes in
            for (i, sample) in bytes.bindMemory(to: Int16.self).enumerated() {
                samples[i] = Float(sample) / 32768
                peak = max(peak, abs(samples[i]))
            }
        }
        levels.append(min(1, Double(peak) * 2.5))
        queued += count
        player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self, weak player] _ in
            Task { @MainActor [weak self, weak player] in
                guard let self, let player, self.player === player else { return }
                self.queued -= count
                self.levels.removeFirst()
                played(self.levels.first ?? 0)
            }
        }
    }

    // Schedule buffers before starting the player. A short reply may end
    // before reaching the threshold, so flush it on the server’s done frame.
    func startIfReady(final: Bool) throws -> Double? {
        guard let player, !player.isPlaying, queued > 0,
              final || queued >= startupFrames else { return nil }
        try player.playAudio()
        return levels.first
    }

    func closeOutput() {
        let node = player
        player = nil
        node?.stop()
        speaker?.stop()
        speaker = nil
        queued = 0
        levels.removeAll()
    }

    func stop() {
        closeInput()
        closeOutput()
        try? audio.setActive(false, options: .notifyOthersOnDeactivation)
    }
}
