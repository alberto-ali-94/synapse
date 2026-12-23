//
//  NovaProtocol.swift
//  NovaLab
//
//  Created by Alberto Alì on 21/12/2026.
//

import Foundation

struct TextRequest: Encodable {
    let type: String = "text"
    let seq: Int
    let text: String
}



struct ServerEvent: Decodable {
    let type: String
    let seq: Int
    let text: String?
    let code: String?
    let followup: String?
    let regenerable: Bool?
}

struct ServerChallenge: Decodable {
    let type: String
    let nonce: String
    let keyHint: String?

    enum CodingKeys: String, CodingKey {
        case type, nonce
        case keyHint = "key_hint"
    }
}

struct SessionReady: Decodable {
    let type: String
    let profile: String
    let features: [String]?
    let backend: String?
    let version: Int?
    let idle: Int?
    let lifetime: Int?
}
