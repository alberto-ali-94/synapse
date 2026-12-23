import SwiftUI
import AVFoundation

struct ContentView: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reducedMotion
    @AppStorage("haptics") private var haptics = true
    @AppStorage("energySaving") private var energySaving = false
    private enum Sheet: String, Identifiable {
        case chat, profile
        var id: String { rawValue }
    }
    @State private var sheet: Sheet?
    @State private var session = NovaSession()
    @State private var warmupID: UUID? = UUID()
    
    private var covered: Bool { session.isOpening || !session.openingError.isEmpty || warmupID != nil }
    
    private var activeWarmup: UUID? {
        scenePhase == .active && !session.isOpening ? warmupID : nil
    }
    
    private func revealStar(_ id: UUID) {
        guard activeWarmup == id else { return }
        warmupID = nil
    }
    
    var body: some View {
        GeometryReader { proxy in
            let h = proxy.size.height
            let w = proxy.size.width
            let compact = h < 450
            let diameter = min(40, max(32,w * 0.09))
            ZStack {
                surface()
                Text("NOVA")
                    .font(.system(size: 17, weight: .semibold))
                    .tracking(5)
                    .frame(width: 90, alignment: .center)
                    .foregroundStyle(.white)
                    .frame(height: 44)
                    .position(x: w / 2, y: max(h*0.103, proxy.safeAreaInsets.top + 22))
                Button {
                    sheet = .profile
                } label: {
                    Text("AA").font(.system(size: diameter*0.36))
                        .foregroundStyle(.white).frame(width: diameter,height: diameter)
                        .background(.white.opacity(0.08),in: Circle())
                        .overlay(Circle().stroke(.white.opacity(0.2)))
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Profilo e impostazioni")
                .position(x: w*0.93-diameter/2,y: max(h*0.103,proxy.safeAreaInsets.top+22))
                homeGreeting(size: compact ? 19 : min(32, w * 0.08))
                    .foregroundStyle(Vespro.ink)
                    .shadow(color: .black.opacity(0.48), radius: 5)
                    .position(x: w/2, y: h*0.70)
                HStack {
                    Button {
                        sheet = .chat
                    } label: {
                        Image(systemName: "message")
                            .vesproControl(compact: compact)
                    }.buttonStyle(.plain)
                        .accessibilityLabel("Chat")
                    Spacer()
                    Button {
                        if session.voiceActive {
                            session.stopVoice()
                        } else if session.connectionState != .connected {
                            sheet = .profile
                        } else {
                            session.startVoice()
                        }
                    } label: {
                        Image(systemName: session.voiceActive ? "stop.fill" : "mic")
                            .foregroundStyle(session.voiceActive ? Color(rgb: 0xffaf8a) : Vespro.accentInk)
                            .font(.system(size: compact ? 22 : min(w*0.072, 29), weight: .light))
                            .frame(width: compact ? 46 : min(w*0.18, 72),height: compact ? 46 : min(w*0.18, 72))
                            .background {
                                if session.voiceActive {
                                    Circle().fill(Color(rgb: 0x412227))
                                } else {
                                    Circle().fill(Vespro.accent)
                                }
                            }
                            .overlay(Circle().stroke(session.voiceActive ? Color(rgb: 0xff9a79) : .white.opacity(0.28)))
                            .shadow(color: Color(rgb: 0xff6643).opacity(0.19), radius: 18, y: 6)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(session.voiceActive ? "Termina conversazione vocale" : "Avvia conversazione vocale")
                    .accessibilityValue(session.voiceActive ? session.voiceState.rawValue : "")
                    .disabled(!session.voiceActive && (session.isWaiting || session.connectionState == .connecting))
                    Spacer()
                    Image(systemName: "square.grid.2x2")
                        .vesproControl(compact: compact)
                        .accessibilityHidden(true)
                }
                .font(.system(size: compact ? 18 : 20, weight: .light))
                .foregroundStyle(Vespro.ink)
                .frame(width: min(w*0.62,248))
                .position(x: w/2,y: h*0.875)
            }
        }
        .allowsHitTesting(!covered)
        .accessibilityHidden(covered)
        .overlay {
            if covered {
                OpeningCover(session: session)
                    .transition(.opacity)
            }
        }
        .animation(reducedMotion || covered ? nil : .easeOut(duration: 0.35), value: covered)
        .ignoresSafeArea()
        .privacyCover()
        .sensoryFeedback(.selection, trigger: session.voiceActive) { _, _ in haptics && scenePhase == .active }
        .sheet(item: $sheet) { page in
            Group {
                switch page {
                case .profile:
                    ProfileView(session: session) { sheet = .chat }
                case .chat:
                    ChatView(session: session) { sheet = .profile }
                }
            }.privacyCover()
        }
        .preferredColorScheme(.dark)
        .onChange(of: sheet) {
            if sheet != nil { session.stopVoice() }
        }
        .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.didBecomeInactiveNotification)) { _ in
            session.stopVoice("Audio interrotto. Tocca il microfono per riprendere.")
        }
        .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.routeChangeNotification)) { event in
            if (event.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt) == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue {
                session.stopVoice("Dispositivo audio scollegato.")
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.mediaServicesWereResetNotification)) { _ in
            session.stopVoice("Servizio audio riavviato. Tocca il microfono per riprendere.")
        }
        .alert("Conversazione vocale", isPresented: Binding(
            get: { !session.voiceNotice.isEmpty },
            set: { if !$0 { session.voiceNotice = "" } }
        )) {
            Button("OK") { session.voiceNotice = "" }
        } message: { Text(session.voiceNotice) }
            .onChange(of: scenePhase, initial: true) {
                switch scenePhase {
                case .active: session.activate()
                case .inactive:
                    if warmupID != nil { warmupID = UUID() }
                case .background:
                    warmupID = UUID()
                    sheet = nil
                    session.suspend()
                @unknown default: break
                }
            }
            .task(id: activeWarmup) {
                // An unavailable drawable or a paused debug renderer must not lock the UI.
                guard let id = activeWarmup else { return }
                do { try await Task.sleep(for: .seconds(2)) } catch { return }
                revealStar(id)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIApplication.protectedDataWillBecomeUnavailableNotification)) { _ in
                warmupID = UUID()
                session.suspend()
            }
    }

    private func surface() -> some View {
        let config = NovaRenderSettings(state: session.voiceState,
                                        conversationActive: session.voiceActive,
                                        audioLevel: session.voiceLevel)
        return NovaStarView(settings: config, obscured: sheet != nil, energySaving: energySaving, warmupID: activeWarmup, onReady: revealStar)
    }

    private func homeGreeting(size: CGFloat) -> some View {
        let hidden = session.voiceActive
        let fade = hidden ? Animation.easeOut(duration: 0.16)
                          : Animation.easeInOut(duration: 0.75).delay(0.48)
        return Text("Ciao, Alberto.")
            .font(.custom("Georgia", size: size))
            .opacity(hidden ? 0 : 1)
            .accessibilityHidden(hidden)
            .animation(reducedMotion ? nil : fade, value: hidden)
    }
}

private struct PrivacyCover: ViewModifier {
    @Environment(\.scenePhase) private var phase

    func body(content: Content) -> some View {
        content
            .privacySensitive()
            .accessibilityHidden(phase != .active)
            .overlay {
                if phase != .active {
                    Vespro.background.ignoresSafeArea().overlay(Text("NOVA").tracking(6))
                }
            }
    }
}

private extension View {
    func privacyCover() -> some View { modifier(PrivacyCover()) }

    func vesproControl(compact: Bool) -> some View {
        let size: CGFloat = compact ? 44 : 48
        return frame(width: size, height: size)
            .background(.white.opacity(0.03), in: Circle())
            .overlay(Circle().stroke(Vespro.ink.opacity(0.12)))
    }
}

// Face ID may suspend Metal while the scene is inactive. Keep the cover static.
private struct OpeningCover: View {
    let session: NovaSession
    @State private var delayed = false
    @State private var canCancel = false
    
    var body: some View {
        ZStack {
            Vespro.background
            Text("NOVA")
                .font(.custom("Georgia", size: 28))
                .tracking(6)
                .foregroundStyle(.white)
                .accessibilityLabel("Accesso a Nova")
            VStack(spacing: 12) {
                if !session.openingError.isEmpty {
                    Text(session.openingError).font(.subheadline).multilineTextAlignment(.center)
                    Button("Riprova") { Task { await session.retryOpening() } }
                        .buttonStyle(.borderedProminent)
                    Button("Continua offline") { session.disconnect() }
                } else if delayed && session.isOpening {
                    ProgressView("Connessione…").tint(.white)
                    if canCancel {
                        Button("Annulla connessione", action: session.disconnect)
                            .buttonStyle(.bordered).frame(minHeight: 44)
                    }
                }
            }
            .foregroundStyle(Vespro.ink)
            .padding(.horizontal, 28)
            .frame(maxHeight: .infinity, alignment: .bottom)
            .padding(.bottom, 60)
        }
        .task(id: session.isOpening) {
            delayed = false
            canCancel = false
            guard session.isOpening else { return }
            do {
                try await Task.sleep(for: .seconds(2))
                delayed = true
                try await Task.sleep(for: .seconds(3))
                canCancel = true
            } catch { return }
        }
    }
}

#if DEBUG
#Preview { ContentView() }
#endif
