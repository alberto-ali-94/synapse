//
//  ChatMessage.swift
//  NovaLab
//
//  Created by Alberto Alì on 21/12/2026.
//

import Foundation

enum MessageSender {
    case user
    case nova
}

struct ChatMessage: Identifiable {
    let id: UUID = UUID()
    let text: String
    let sender: MessageSender
}
