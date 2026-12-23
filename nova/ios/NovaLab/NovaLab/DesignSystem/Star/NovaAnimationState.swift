import Foundation

// Match NovaUniforms exactly. SIMD4 avoids the implicit padding of float3.
struct NovaShaderUniforms {
    var viewport: SIMD4<Float>
    var timing: SIMD4<Float>
    var activity: SIMD4<Float>
    var motion: SIMD4<Float>
}

struct NovaAnimationState {
    private var time = 0.0
    private var turn = 0.0
    private var travel = 0.0
    private var dust = 0.0
    private var orbit = 0.0
    private var listening = 0.0
    private var thinking = 0.0
    private var speaking = 0.0
    private var voice = 0.0

    // Accumulate in Double like the JavaScript clock, then upload floats.
    mutating func advance(_ delta: Double, settings: NovaRenderSettings) {
        let dt = min(0.08, max(0, delta))
        if !settings.reduced { time += dt }
        let mode = settings.state
        let level = settings.audioLevel.isFinite ? min(1, max(0, settings.audioLevel)) : 0
        // Stay centered during microphone setup and the gap between turns.
        // Reversing travel mid-transition also handles a quick second tap.
        let centered = settings.conversationActive || mode != .idle
        let step = settings.reduced ? 1 : dt / 0.72
        travel = min(1, max(0, travel + (centered ? step : -step)))
        let k = settings.reduced ? 1 : 1 - exp(-dt * 6)
        listening += k * ((mode == .listening ? 1 : 0) - listening)
        thinking += k * ((mode == .thinking ? 1 : 0) - thinking)
        speaking += k * ((mode == .speaking ? 1 : 0) - speaking)
        // The microphone gently lights the core. Playback uses the full halo.
        let target = settings.reduced ? 0 : (speaking + 0.32 * listening) * level
        // Faster attack than release keeps the local halo from flickering.
        let tau = target > voice ? 0.065 : 0.18
        voice += (target - voice) * (settings.reduced ? 1 : 1 - exp(-dt / tau))
        if !settings.reduced {
            turn += dt * 1.65 * thinking
            dust += dt * (0.016 - 0.37 * listening + 0.42 * speaking + 0.18 * voice)
            orbit += dt * (0.035 + 1.15 * thinking)
        }
    }

    func uniforms(size: CGSize) -> NovaShaderUniforms {
        // The entire star shares this radius, including the full-screen halo.
        let eased = travel * travel * (3 - 2 * travel)
        let centerY = 0.411 + 0.089 * eased
        let breath = 0.029 * sin(1.48 * time) + listening * (0.045 + 0.042 * sin(2.6 * time))
        let radius = 143 * (1 + breath - 0.245 * thinking - 0.055 * speaking + 0.115 * voice)
        return NovaShaderUniforms(
            viewport: SIMD4(Float(size.width), Float(size.height), 0, 0),
            timing: SIMD4(Float(time), Float(turn), Float(radius), 0),
            activity: SIMD4(Float(listening), Float(thinking), Float(voice), 0),
            motion: SIMD4(Float(centerY), Float(speaking), Float(dust), Float(orbit))
        )
    }
}
