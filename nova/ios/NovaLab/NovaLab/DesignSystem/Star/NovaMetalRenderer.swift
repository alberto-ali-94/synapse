import MetalKit
import QuartzCore

@MainActor
final class NovaMetalRenderer: NSObject, MTKViewDelegate {
    private let queue: MTLCommandQueue
    private let pipeline: MTLRenderPipelineState
    private let strands: MTLRenderPipelineState
    private let sparks: MTLRenderPipelineState
    private var animation = NovaAnimationState()
    private var last: CFTimeInterval?
    var settings = NovaRenderSettings()
    private var warmupID: UUID?
    private var framesRemaining = 0
    private var onReady: ((UUID) -> Void)?

    func prepareReveal(id: UUID?, onReady: ((UUID) -> Void)?) {
        guard warmupID != id else { return }
        warmupID = id
        self.onReady = id == nil ? nil : onReady
        framesRemaining = settings.reduced ? 1 : 3
    }

    private func presented(_ id: UUID) {
        guard warmupID == id, framesRemaining > 0 else { return }
        framesRemaining -= 1
        if framesRemaining == 0 {
            onReady?(id)
            onReady = nil
        }
    }

    #if DEBUG
    // Opt in from Xcode to measure display cadence without logging user activity.
    private var measuring = ProcessInfo.processInfo.environment["NOVA_FRAME_TIMING"] == "1"
    private var previousPresentation: CFTimeInterval?
    private var intervals: [Double] = []

    private func sample(_ timestamp: CFTimeInterval) {
        guard measuring, timestamp > (previousPresentation ?? 0) else { return }
        defer { previousPresentation = timestamp }
        guard let previousPresentation else { return }
        intervals.append((timestamp - previousPresentation) * 1000)
        if intervals.count == 300 {
            let sorted = intervals.sorted()
            let fps = 300_000 / intervals.reduce(0, +)
            print(String(format: "NovaFrames fps=%.2f median=%.2f p95=%.2f max=%.2f over25ms=%d",
                         fps, sorted[149], sorted[284], sorted[299], sorted.filter { $0 > 25 }.count))
            measuring = false
        }
    }
    #endif

    init(device: MTLDevice) throws {
        guard let queue = device.makeCommandQueue(),
              let library = device.makeDefaultLibrary() else { throw RenderError.resources }
        self.queue = queue
        let descriptor = MTLRenderPipelineDescriptor()
        descriptor.vertexFunction = library.makeFunction(name: "novaVertex")
        descriptor.fragmentFunction = library.makeFunction(name: "novaFragment")
        // The shader already produces display values. An sRGB target would encode twice.
        descriptor.colorAttachments[0].pixelFormat = .bgra8Unorm
        pipeline = try device.makeRenderPipelineState(descriptor: descriptor)
        descriptor.vertexFunction = library.makeFunction(name: "strandVertex")
        descriptor.fragmentFunction = library.makeFunction(name: "strandFragment")
        let attachment = descriptor.colorAttachments[0]!
        attachment.isBlendingEnabled = true
        attachment.sourceRGBBlendFactor = .sourceAlpha
        attachment.destinationRGBBlendFactor = .one
        attachment.sourceAlphaBlendFactor = .zero
        attachment.destinationAlphaBlendFactor = .one
        strands = try device.makeRenderPipelineState(descriptor: descriptor)
        descriptor.vertexFunction = library.makeFunction(name: "sparkVertex")
        descriptor.fragmentFunction = library.makeFunction(name: "sparkFragment")
        sparks = try device.makeRenderPipelineState(descriptor: descriptor)
        super.init()
    }

    enum RenderError: Error { case resources }

    func resetClock() {
        last = nil
        #if DEBUG
        previousPresentation = nil
        intervals.removeAll()
        #endif
    }

    func mtkView(_ view: MTKView, drawableSizeWillChange size: CGSize) {}

    func draw(in view: MTKView) {
        guard !settings.paused, let command = queue.makeCommandBuffer(),
              let pass = view.currentRenderPassDescriptor, let drawable = view.currentDrawable,
              let encoder = command.makeRenderCommandEncoder(descriptor: pass) else { return }
        let now = CACurrentMediaTime()
        animation.advance(now - (last ?? now), settings: settings)
        last = now
        var uniforms = animation.uniforms(size: view.drawableSize)
        encoder.setRenderPipelineState(pipeline)
        let segments = 120
        uniforms.viewport.w = Float(segments)
        uniforms.activity.w = 82
        encoder.setFragmentBytes(&uniforms, length: MemoryLayout<NovaShaderUniforms>.stride, index: 0)
        encoder.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
        encoder.setRenderPipelineState(strands)
        encoder.setVertexBytes(&uniforms, length: MemoryLayout<NovaShaderUniforms>.stride, index: 0)
        encoder.drawPrimitives(type: .triangleStrip, vertexStart: 0,
                               vertexCount: 2 * (segments + 1),
                               instanceCount: 3 * Int(uniforms.activity.w))
        encoder.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 34, instanceCount: 255 + 11 * 5, baseInstance: 3 * Int(uniforms.activity.w))
        encoder.setRenderPipelineState(sparks)
        // The first 255 points follow the rays. The rest drift through the star.
        encoder.drawPrimitives(type: .point, vertexStart: 0,
                               vertexCount: 255 + 540)
        encoder.endEncoding()
        // The first frame after resetClock has zero elapsed time. Wait for
        // subsequent presentations, not just command submission, before fading.
        if let id = warmupID, framesRemaining > 0 {
#if targetEnvironment(simulator)
            // The simulator SDK does not expose drawable presentation callbacks.
            command.addCompletedHandler { [weak self] buffer in
                guard let self, buffer.status == .completed else { return }
                Task { @MainActor in self.presented(id) }
            }
#else
            drawable.addPresentedHandler { [weak self] frame in
                guard let self, frame.presentedTime > 0 else { return }
                Task { @MainActor in self.presented(id) }
            }
#endif
        }
        #if DEBUG && !targetEnvironment(simulator)
        if measuring && warmupID == nil {
            drawable.addPresentedHandler { [weak self] frame in
                let time = frame.presentedTime
                guard let self, time > 0 else { return }
                Task { @MainActor in self.sample(time) }
            }
        }
        #endif
        command.present(drawable)
        command.commit()
    }
}
