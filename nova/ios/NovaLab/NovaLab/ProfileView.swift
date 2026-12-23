import SwiftUI

struct ProfileView: View {
    let session: NovaSession
    var openChat: () -> Void = {}
    @Environment(\.dismiss) private var dismiss
    @State private var confirmDisconnect = false

    private var status: String {
        switch session.connectionState {
        case .connected: "Connesso"
        case .connecting: "Connessione in corso…"
        case .disconnected: "Non connesso"
        case .failed: "Connessione non riuscita"
        }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 24) {
                    VStack(spacing: 12) {
                        Text("AA")
                            .font(.title2)
                            .frame(width: 76, height: 76)
                            .background(.white.opacity(0.1), in: Circle())
                            .overlay(Circle().stroke(.white.opacity(0.4)))
                        Text("Alberto").font(.custom("Georgia", size: 30))
                    }
                    VStack(alignment: .leading, spacing: 16) {
                        HStack {
                            Label("Nova", systemImage: "network")
                            Spacer()
                            Text(status).font(.subheadline).multilineTextAlignment(.trailing)
                        }
                        Divider()
                        if session.connectionState == .connected {
                            Label("iPhone associato", systemImage: "checkmark.shield")
                            if let start = session.connectedAt {
                                LabeledContent("Connesso dalle", value: start.formatted(date: .omitted, time: .shortened))
                            }
                            if let idle = session.capabilities?.idle, let lifetime = session.capabilities?.lifetime {
                                Text("Blocco dopo \(idle / 60) min di inattività o \(lifetime / 60) min di sessione.")
                                    .font(.footnote).foregroundStyle(.secondary)
                            }
                            Button {
                                confirmDisconnect = true
                            } label: {
                                Label("Disconnetti", systemImage: "lock")
                                    .frame(maxWidth: .infinity, minHeight: 34)
                            }
                            .buttonStyle(.bordered)
                        } else if session.connectionState == .connecting {
                            Button("Annulla connessione") { session.disconnect() }
                        } else {
                            if session.hasLocalKey {
                                Label("Chiave presente su iPhone", systemImage: "key")
                            }
                            if !session.notice.isEmpty {
                                Text(session.notice).font(.subheadline)
                            }
                            Button {
                                Task { await session.connect() }
                            } label: {
                                Label("Connetti", systemImage: "faceid")
                                    .frame(maxWidth: .infinity, minHeight: 34)
                            }
                            .buttonStyle(.bordered)
                            .disabled(session.pairingBusy)
                            Divider()
                            DisclosureGroup("Associazione iPhone") {
                                VStack(alignment: .leading, spacing: 12) {
                                    Text("Solo per la prima configurazione. Se hai già associato questo iPhone, usa Connetti.")
                                        .font(.subheadline)
                                    if session.pairing.isEmpty {
                                        Button("Associa iPhone") { Task { await session.pair() } }
                                            .buttonStyle(.bordered)
                                            .disabled(session.pairingBusy)
                                    } else {
                                        Text(session.pairing)
                                            .font(.caption.monospaced())
                                            .textSelection(.enabled)
                                            .privacySensitive()
                                    }
                                }.padding(.top, 8)
                            }
                        }
                    }
                    .padding(20)
                    .background(.black.opacity(0.44), in: RoundedRectangle(cornerRadius: 22))
                    NavigationLink {
                        NovaSettings(session: session, openChat: openChat)
                    } label: {
                        Label("Impostazioni", systemImage: "gearshape")
                        Spacer()
                        Image(systemName: "chevron.right")
                    }
                    .padding(20)
                    .background(.black.opacity(0.44), in: RoundedRectangle(cornerRadius: 22))
                }
                .frame(maxWidth: 480)
                .padding(22)
                .frame(maxWidth: .infinity)
            }
            .foregroundStyle(.white)
            .tint(.white)
            .background(Vespro.background.ignoresSafeArea())
            .navigationTitle("Profilo")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Fine") { dismiss() }
                }
            }
            .confirmationDialog("Disconnetterti da Nova?", isPresented: $confirmDisconnect, titleVisibility: .visible) {
                Button("Disconnetti", role: .destructive) { session.disconnect() }
                Button("Annulla", role: .cancel) {}
            } message: {
                Text("I messaggi di questa sessione spariranno dalla chat. L’iPhone resterà associato.")
            }
        }
        .presentationDragIndicator(.visible)
    }
}

private struct NovaSettings: View {
    let session: NovaSession
    let openChat: () -> Void
    @AppStorage("voice") private var voice = "Achernar"
    @AppStorage("readingRate") private var rate = 1.0
    @AppStorage("haptics") private var haptics = true
    @AppStorage("energySaving") private var energySaving = false

    var body: some View {
        Form {
            Section("Voce") {
                Picker("Voce di Nova", selection: $voice) {
                    Text("Achernar").tag("Achernar")
                    Text("Charon").tag("Charon")
                }.disabled(!session.supports("voice.select"))
                LabeledContent("Velocità", value: rate.formatted(.number.precision(.fractionLength(2))) + "×")
                Slider(value: $rate, in: 0.75...1.5, step: 0.05)
                    .accessibilityLabel("Velocità di lettura")
            }
            Section("Interfaccia") {
                Toggle("Feedback aptico", isOn: $haptics)
                Toggle("Limita le animazioni a 30 fps", isOn: $energySaving)
            }
            Section("Memoria") {
                Button("Mostra i ricordi in chat") {
                    if session.sendMessage("Elenca tutti i ricordi") { openChat() }
                }.disabled(session.connectionState != .connected || session.isWaiting)
                Text("Per modificare o eliminare un ricordo, indica l’argomento in chat e conferma la proposta di Nova.")
                    .font(.footnote)
            }
            Section("Privacy") {
                Text("Quando lasci l’app, Nova chiude la sessione e svuota chat e bozza. I ricordi restano sul server.")
                Button("Chiudi sessione e svuota chat", role: .destructive) {
                    confirmLock = true
                }.disabled(session.connectionState != .connected)
            }
            Section("Informazioni") {
                LabeledContent("NovaLab", value: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "—")
                LabeledContent("Backend", value: session.capabilities?.backend ?? "—")
                LabeledContent("Protocollo server", value: session.capabilities?.version.map { "v\($0)" } ?? "—")
            }
        }
        .tint(Vespro.accent)
        .navigationTitle("Impostazioni")
        .confirmationDialog("Chiudere la sessione e svuotare la chat?", isPresented: $confirmLock) {
            Button("Disconnetti", role: .destructive) { session.disconnect() }
        }
    }

    @State private var confirmLock = false
}

#Preview {
    ProfileView(session: NovaSession())
}
