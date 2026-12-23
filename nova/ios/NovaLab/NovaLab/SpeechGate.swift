import Foundation

// Local endpoint detection on 50 ms mono, 16 kHz PCM16 frames.
// Only send audio once speech starts, including the preceding 250 ms.
nonisolated struct SpeechGate {
    static let frameBytes = 1600
    private var preRoll = [Data]()
    private var onset = 0
    private var floor = 0.002
    private var quiet = 0
    private var frames = 0
    private(set) var level = 0.0
    var started: Bool { frames > 0 }
    var finished: Bool { quiet >= 18 || frames >= 1180 }

    mutating func feed(_ frame: Data) -> Data? {
        let rms = frame.withUnsafeBytes { bytes in
            var power = 0.0
            for sample in bytes.bindMemory(to: Int16.self) {
                let x = Double(sample) / 32768
                power += x * x
            }
            return sqrt(power / Double(frame.count / 2))
        }
        // Reuse the detector’s RMS for the meter without changing speech thresholds.
        level = min(1, sqrt(max(0, rms - floor) * 10))
        let speech = rms > max(started ? 0.006 : 0.011, floor * (started ? 1.8 : 3.2))
        if !started {
            if !speech { floor = 0.92 * floor + 0.08 * rms }
            preRoll.append(frame)
            if preRoll.count > 5 { preRoll.removeFirst() }
            onset = speech ? onset + 1 : max(0, onset - 1)
            guard onset >= 3 else { return nil }
            frames = preRoll.count
            return preRoll.reduce(into: Data()) { $0.append($1) }
        }
        quiet = speech ? 0 : quiet + 1
        frames += 1
        return frame
    }
}
