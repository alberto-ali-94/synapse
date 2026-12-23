//
//  MessageBubble.swift
//  NovaLab
//
//  Created by Alberto Alì on 21/12/2026.
//

import SwiftUI

struct MessageBubble: View {
    let message: ChatMessage
    var streaming = false

    private var bubbleBackground: Color {
        message.sender == .user ? Color(rgb: 0x32252b) : Color(rgb: 0x55271b)
    }

    var body: some View {
        HStack{
            if message.sender == .user {
                Spacer(minLength: 60)
            }
            Group {
                if message.sender == .nova && !streaming {
                    MarkdownReply(text: message.text)
                } else {
                    Text(verbatim: message.text)
                }
            }
                .textSelection(.enabled)
                .contextMenu {
                    Button("Copia", systemImage: "doc.on.doc") {
                        UIPasteboard.general.setItems([["public.utf8-plain-text": message.text]],
                            options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(120)])
                    }
                }
                .foregroundStyle(.white)
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .background(bubbleBackground, in: RoundedRectangle(cornerRadius: 18))
            if message.sender == .nova {
                Spacer(minLength: 60)
            }
        }
    }
}

private struct MarkdownReply: View {
    let text: String

    var body: some View {
        let sections = text.components(separatedBy: "```")
        VStack(alignment: .leading, spacing: 6) {
            ForEach(sections.indices, id: \.self) { index in
                let block = sections[index].trimmingCharacters(in: .newlines)
                if index.isMultiple(of: 2) {
                    let prose = block.replacingOccurrences(of: #"(?m)^[-*] "#, with: "• ", options: .regularExpression)
                    let formatted = try? AttributedString(markdown: prose,
                        options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))
                    Text(formatted ?? AttributedString(prose))
                } else {
                    ScrollView(.horizontal) {
                        Text(verbatim: block).font(.system(.footnote, design: .monospaced))
                            .fixedSize().padding(10)
                    }.background(.black.opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
                }
            }
        }
    }
}

#Preview {
    VStack {
        MessageBubble(
            message: ChatMessage(text: "Ciao Nova!", sender: .user)
        )

        MessageBubble(
            message: ChatMessage(text: "Ciao Alberto!", sender: .nova)
        )
    }
    .padding()
    .background(Color.black)
}
