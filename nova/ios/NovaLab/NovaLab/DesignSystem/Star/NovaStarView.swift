import SwiftUI
import MetalKit

struct NovaStarView: UIViewRepresentable {
    var settings = NovaRenderSettings()
    var obscured = false
    var energySaving = false
    var warmupID: UUID? = nil
    var onReady: ((UUID) -> Void)? = nil
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduced

    func makeCoordinator() -> NovaMetalRenderer? {
        guard let device = MTLCreateSystemDefaultDevice() else { return nil }
        do { return try NovaMetalRenderer(device: device) }
        catch {
            print("Nova Metal initialization failed: \(error)")
            return nil
        }
    }

    func makeUIView(context: Context) -> NovaSurface {
        let view = NovaSurface(frame: .zero, device: MTLCreateSystemDefaultDevice())
        view.isPaused = true
        view.preferredFramesPerSecond = 60
        view.autoResizeDrawable = false
        view.colorPixelFormat = .bgra8Unorm
        (view.layer as? CAMetalLayer)?.colorspace = CGColorSpace(name: CGColorSpace.sRGB)
        view.delegate = context.coordinator
        view.isUserInteractionEnabled = false
        return view
    }

    func updateUIView(_ view: NovaSurface, context: Context) {
        guard let renderer = context.coordinator else { return }
        var config = settings
        config.paused = phase != .active || (obscured && warmupID == nil)
        view.preferredFramesPerSecond = energySaving ? 30 : 60
        config.reduced = reduced
        if config.paused != renderer.settings.paused || reduced != renderer.settings.reduced {
            renderer.resetClock()
        }
        renderer.settings = config
        renderer.prepareReveal(id: warmupID, onReady: onReady)
        let paused = config.paused || reduced
        if view.isPaused != paused { view.isPaused = paused }
        if view.enableSetNeedsDisplay != reduced { view.enableSetNeedsDisplay = reduced }
        if reduced && !config.paused { view.setNeedsDisplay() }
    }

    static func dismantleUIView(_ view: NovaSurface, coordinator: NovaMetalRenderer?) {
        view.isPaused = true
        view.delegate = nil
    }
}

final class NovaSurface: MTKView {
    override func layoutSubviews() {
        super.layoutSubviews()
        // Bound fragment work on high-density screens.
        let longest = max(bounds.width, bounds.height)
        guard longest > 0 else { return }
        let scale = min(traitCollection.displayScale, 3, 1800 / longest)
        let size = CGSize(width: (bounds.width * scale).rounded(), height: (bounds.height * scale).rounded())
        if drawableSize != size { drawableSize = size }
    }
}

#if DEBUG
#Preview("Stella") { NovaStarView().background(.black) }
#Preview("Idle") { NovaStarView(settings: .init(state: .idle)) }
#Preview("Listening") { NovaStarView(settings: .init(state: .listening)) }
#Preview("Thinking") { NovaStarView(settings: .init(state: .thinking)) }
#Preview("Speaking") { NovaStarView(settings: .init(state: .speaking, audioLevel: 0.65)) }
#endif
