//
//  ChatView.swift
//  NovaLab
//
//  Created by Alberto Alì on 21/12/2026.
//

import SwiftUI

struct ChatView: View {
    @FocusState private var isEditing: Bool
    @State private var followsBottom = true
    @State private var nearBottom = true
    @State private var dragging = false
    @State private var jump = 0
    @AppStorage("haptics") private var haptics = true
    @Bindable var session: NovaSession
    let openProfile: () -> Void
    private var count: Int {
        session.draft.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count
    }

    var body: some View {
        VStack(spacing: 12) {
            if session.connectionState == .connecting {
                ProgressView("Connessione…")
            } else if session.connectionState != .connected {
                Text(session.notice.isEmpty ? "Nova è disconnessa" : session.notice)
                    .font(.subheadline).multilineTextAlignment(.center)
                Button(session.hasLocalKey ? "Riprova" : "Apri il profilo") {
                    if session.hasLocalKey { Task { await session.connect() } }
                    else { openProfile() }
                }.buttonStyle(.bordered)
            }
            transcript
            if count > 4000 {
                Text("Superi il limite di 4.000 caratteri di \(count - 4000).").font(.caption)
            }
            composer
        }
        .padding()
        .background(Vespro.background.ignoresSafeArea())
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled(isEditing)
        .onChange(of: session.connectionState) {
            if session.connectionState != .connected { isEditing = false }
        }
        .sensoryFeedback(.selection, trigger: jump) { _, _ in haptics }
    }

    private var transcript: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(session.messages) { item in
                        MessageBubble(message: item)
                    }
                    if !session.partial.isEmpty {
                        MessageBubble(message: ChatMessage(text: session.partial, sender: .nova), streaming: true)
                    } else if session.isWaiting {
                        if session.cancelling { Text("Interruzione in corso…").font(.caption) }
                        else { ReplyIndicator() }
                    } else if session.connectionState == .connected {
                        if !session.notice.isEmpty { Text(session.notice).font(.caption) }
                        if session.canRegenerate {
                            Button("Rigenera", systemImage: "arrow.clockwise", action: session.regenerate)
                                .font(.subheadline).frame(minHeight: 44)
                        } else if !session.notice.isEmpty, let last = session.messages.last, last.sender == .user {
                            Button("Rivedi e riprova") {
                                session.draft = last.text
                                isEditing = true
                            }.disabled(!session.draft.isEmpty)
                        }
                    }
                    Color.clear.frame(height: 1).id("bottom")
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            .accessibilityIdentifier("transcript")
            .scrollDismissesKeyboard(.interactively)
            .contentShape(Rectangle())
            .simultaneousGesture(TapGesture().onEnded { isEditing = false })
            .onScrollGeometryChange(for: Bool.self) { geometry in
                geometry.contentSize.height - geometry.visibleRect.maxY < 48
            } action: { _, near in
                nearBottom = near
                if dragging || near { followsBottom = near }
            }
            .onScrollPhaseChange { _, phase in
                dragging = phase == .interacting || phase == .decelerating
                if dragging { followsBottom = nearBottom }
            }
            .overlay(alignment: .bottomTrailing) {
                if !nearBottom {
                    Button { jump += 1 } label: {
                        Image(systemName: "arrow.down").frame(width: 44, height: 44)
                            .background(.regularMaterial, in: Circle())
                    }.accessibilityLabel("Vai all’ultimo messaggio")
                }
            }
            .onChange(of: jump, initial: true) {
                followsBottom = true
                proxy.scrollTo("bottom", anchor: .bottom)
            }
            .onChange(of: session.messages.last?.id) {
                if followsBottom { proxy.scrollTo("bottom", anchor: .bottom) }
            }
            .onChange(of: session.partial) {
                if followsBottom { proxy.scrollTo("bottom", anchor: .bottom) }
            }
            .onChange(of: isEditing) {
                if followsBottom && !session.messages.isEmpty { proxy.scrollTo("bottom", anchor: .bottom) }
            }
        }
        .tint(.white)
    }

    private var composer: some View {
        HStack(alignment: .bottom) {
            TextField("Scrivi a Nova…", text: $session.draft, axis: .vertical)
                .lineLimit(1...6)
                .focused($isEditing)
                .textFieldStyle(.plain)
                .tint(.white)
                .padding(.horizontal, 16).padding(.vertical, 12)
                .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 22))
                .overlay(RoundedRectangle(cornerRadius: 22).stroke(.white.opacity(0.25)))
                .accessibilityIdentifier("draft")
            if isEditing {
                Button("Fine") { isEditing = false }
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(Vespro.ink)
                    .frame(minWidth: 44, minHeight: 44)
            }
            Button {
                if session.canCancel { session.cancelReply() }
                else if session.sendMessage(session.draft) {
                    session.draft = ""
                    jump += 1
                }
            } label: {
                Image(systemName: session.canCancel ? "stop.fill" : "arrow.up")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Vespro.accentInk)
                    .frame(width: 44, height: 44)
                    .background(Vespro.accent, in: Circle())
            }
            .accessibilityLabel(session.canCancel ? "Interrompi risposta" : "Invia messaggio")
            .disabled(!session.canCancel && (!(1...4000).contains(count) || session.isWaiting || session.connectionState != .connected))
        }
    }
}

private struct ReplyIndicator: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 24, paused: reduceMotion)) { clock in
            let time = clock.date.timeIntervalSinceReferenceDate
            HStack(spacing: 5) {
                ForEach(0..<3) { index in
                    let pulse = reduceMotion ? 1 : (1 + sin(time * 5 - Double(index) * 1.3)) / 2
                    Circle()
                        .fill(.white.opacity(0.45 + 0.55 * pulse))
                        .frame(width: 6, height: 6)
                        .offset(y: reduceMotion ? 0 : 1.5 - 3 * pulse)
                }
            }
            .padding(.horizontal, 16)
            .frame(height: 38)
            .background(.black.opacity(0.55), in: Capsule())
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Nova sta rispondendo")
    }
}

#Preview {
    ChatView(session: NovaSession()) {}
}
