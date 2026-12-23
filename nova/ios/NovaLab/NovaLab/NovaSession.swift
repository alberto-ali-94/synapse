import Foundation
import Observation
import AVFoundation

enum ConnectionState {
    case disconnected, connecting, connected, failed
}

@MainActor
@Observable
final class NovaSession {
    private var access: NovaAccess?
    private var socket: URLSessionWebSocketTask?
    private var connectionID: UUID?
    private var receiveTask: Task<Void, Never>?
    private var sender: Task<Void, Never>?
    private var sequence = 1
    private(set) var capabilities: SessionReady?
    private(set) var connectedAt: Date?
    private(set) var hasLocalKey = false
    private(set) var partial = ""
    private(set) var canRegenerate = false
    private(set) var cancelling = false
    private var replacing = false
    var draft = ""
    var openingError = ""
    var canCancel: Bool {
        isWaiting && !voiceTurn && !receivedResult && !cancelling && supports("turn.cancel")
    }

    func supports(_ feature: String) -> Bool {
        capabilities?.features?.contains(feature) == true
    }
    private var receivedResult = false
    private(set) var connectionState: ConnectionState = .disconnected
    private(set) var messages: [ChatMessage] = []
    private(set) var isWaiting = false
    private(set) var notice = ""
    private(set) var pairing = ""
    private(set) var pairingBusy = false
    private var pairingID: UUID?
    private(set) var isOpening = true
    private var foregroundAttempted = false
    private let audio = VoiceAudio()
    private var capture: Task<Void, Never>?
    private var microphoneID: UUID?
    private var voiceTurn = false
    private var hasTranscript = false
    private var receivedAudio = false
    private(set) var voiceActive = false
    private(set) var voiceState = NovaVisualState.idle
    private(set) var voiceLevel = 0.0
    var voiceNotice = ""

    func activate() {
        // Face ID itself can briefly make the scene inactive.
        guard !foregroundAttempted else { return }
        foregroundAttempted = true
        guard connectionID == nil, !pairingBusy else { isOpening = false; return }
        do {
            let keys = try client().localPublicKeys()
            hasLocalKey = !keys.isEmpty
            guard !keys.isEmpty else { isOpening = false; return }
            Task {
                guard foregroundAttempted, isOpening else { return }
                await connect(automaticKeys: keys)
            }
        } catch {
            isOpening = false
            LinkStage.secureEnclave.log("automatic_lookup_failed", code: (error as NSError).code)
        }
    }

    func suspend() {
        foregroundAttempted = false
        disconnect()
        isOpening = true
    }

    private func client() throws -> NovaAccess {
        if let access { return access }
        // The signed app bundles the private deployment URL alongside its public CA.
        guard let file = Bundle.main.url(forResource: "NovaServer", withExtension: "txt"),
              let endpoint = try? String(contentsOf: file, encoding: .utf8),
              let url = URL(string: endpoint.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            throw URLError(.badURL)
        }
        let client = try NovaAccess(endpoint: url)
        access = client
        return client
    }

    func pair() async {
        guard foregroundAttempted, !pairingBusy, pairing.isEmpty, connectionID == nil else { return }
        let id = UUID()
        pairingID = id
        pairingBusy = true
        defer { pairingBusy = false }
        do {
            let keys = try await client().createPairing()
            guard pairingID == id else { return }
            hasLocalKey = true
            pairing = "Chiave pubblica\n\(keys.publicKey)\n\nImpronta SHA-256\n\(keys.fingerprint)"
            notice = "Completa l’associazione sul server."
        } catch {
            if pairingID == id {
                let stage: LinkStage = (error as? NovaAccess.Failure) == .key ? .secureEnclave : .faceID
                notice = LinkFailure(stage, error: error).message
            }
        }
    }

    func connect(automaticKeys: [Data]? = nil) async {
        guard foregroundAttempted, !pairingBusy, connectionID == nil, !Task.isCancelled else { return }
        let id = UUID()
        connectionID = id
        openingError = ""
        connectionState = .connecting
        notice = "Connessione…"
        do {
            let ws = try await client().unlock(automaticKeys: automaticKeys)
            guard id == connectionID else { return }
            pairing = ""
            sequence = 1
            socket = ws
            capabilities = access?.capabilities
            connectedAt = Date()
            hasLocalKey = true
            connectionState = .connected
            isOpening = false
            notice = ""
            receiveTask = Task { [weak self] in
                do {
                    while !Task.isCancelled {
                        let frame = try await ws.receive()
                        guard !Task.isCancelled, let self, self.connectionID == id else { return }
                        try self.consume(frame)
                    }
                } catch {
                    guard !Task.isCancelled, self?.connectionID == id else { return }
                    self?.fail(id, LinkFailure(.receiveText, error: error, socket: ws).message)
                }
            }
        } catch {
            fail(id, (error as? LinkFailure)?.message ?? "Indirizzo del server Nova non valido.")
        }
    }

    func disconnect() {
        isOpening = false
        capture?.cancel()
        stopVoice()
        capture = nil
        voiceTurn = false
        connectionID = nil
        pairingID = nil
        sender?.cancel()
        sender = nil
        connectedAt = nil
        capabilities = nil
        partial = ""
        draft = ""
        openingError = ""
        cancelling = false
        replacing = false
        canRegenerate = false
        receiveTask?.cancel()
        receiveTask = nil
        access?.lock()
        socket = nil
        connectionState = .disconnected
        messages.removeAll()
        pairing = ""
        notice = ""
        isWaiting = false
        receivedResult = false
    }

    private func fail(_ id: UUID, _ reason: String) {
        guard connectionID == id else { return }
        let wasOpening = isOpening
        let wasSpeaking = voiceActive
        disconnect()
        if wasOpening { openingError = reason }
        if wasSpeaking { voiceNotice = "Sessione interrotta. Riconnettiti dal profilo." }
        connectionState = .failed
        notice = reason
    }

    func retryOpening() async {
        isOpening = true
        await connect()
    }

    @discardableResult
    func sendMessage(_ input: String) -> Bool {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...4000).contains(text.unicodeScalars.count),
              let data = try? JSONEncoder().encode(TextRequest(seq: sequence, text: text)),
              submit(String(decoding: data, as: UTF8.self)) else { return false }
        messages.append(ChatMessage(text: text, sender: .user))
        return true
    }

    func regenerate() {
        guard canRegenerate, submit(#"{"type":"regenerate","seq":\#(sequence)}"#) else { return }
        replacing = true
    }

    private func submit(_ payload: String) -> Bool {
        guard !isWaiting, !voiceActive, connectionState == .connected,
              let id = connectionID, let socket else { return false }
        isWaiting = true
        canRegenerate = false
        receivedResult = false
        notice = ""
        sender = Task { [weak self] in
            guard self?.connectionID == id else { return }
            do {
                try await socket.send(.string(payload))
            } catch {
                self?.fail(id, LinkFailure(.sendText, error: error, socket: socket).message)
            }
        }
        return true
    }

    func cancelReply() {
        guard canCancel, let id = connectionID, let socket else { return }
        cancelling = true
        partial = ""
        let pending = sender
        let seq = sequence
        sender = Task { [weak self] in
            await pending?.value
            guard let self, self.connectionID == id, self.sequence == seq, !self.receivedResult else { return }
            do {
                try await socket.send(.string(#"{"type":"turn.cancel","seq":\#(seq)}"#))
            } catch {
                self.fail(id, LinkFailure(.sendText, error: error, socket: socket).message)
            }
        }
    }

    // One writer serializes voice.start, microphone frames and the end marker.
    // The existing receiver handles both text and voice on this same session.
    func startVoice() {
        guard !voiceActive, !isWaiting, let id = connectionID, connectionState == .connected else { return }
        let rate = UserDefaults.standard.double(forKey: "readingRate")
        audio.playbackRate = (0.75...1.5).contains(rate) ? Float(rate) : 1
        voiceActive = true
        voiceNotice = ""
        notice = ""
        beginListening(id, afterPlayback: false)
    }

    private func beginListening(_ id: UUID, afterPlayback: Bool) {
        let turn = UUID()
        microphoneID = turn
        capture = Task { [weak self] in
            if afterPlayback { try? await Task.sleep(for: .milliseconds(260)) }
            guard !Task.isCancelled else { return }
            let allowed = await AVAudioApplication.requestRecordPermission()
            guard let self, self.microphoneID == turn, self.connectionID == id, self.voiceActive,
                  let ws = self.socket else { return }
            guard allowed else {
                self.stopVoice("Abilita il microfono per NovaLab nelle Impostazioni.")
                return
            }
            await self.record(ws, id: id, turn: turn)
        }
    }

    private func record(_ ws: URLSessionWebSocketTask, id: UUID, turn: UUID) async {
        var gate = SpeechGate()
        var pending = Data()
        do {
            let stream = try audio.listen()
            voiceState = .listening
            LinkStage.voice.log("listening")
            captureLoop: for try await chunk in stream {
                guard microphoneID == turn else { break }
                pending.append(chunk)
                while pending.count >= SpeechGate.frameBytes {
                    let frame = Data(pending.prefix(SpeechGate.frameBytes))
                    pending.removeFirst(SpeechGate.frameBytes)
                    let started = gate.started
                    let pcm = gate.feed(frame)
                    voiceLevel = gate.level
                    guard let pcm else { continue }
                    if !started {
                        isWaiting = true
                        canRegenerate = false
                        voiceTurn = true
                        receivedResult = false
                        hasTranscript = false
                        receivedAudio = false
                        let alternate = supports("voice.select") && UserDefaults.standard.string(forKey: "voice") == "Charon"
                        let selection = alternate ? #","voice":"Charon""# : ""
                        try await ws.send(.string(#"{"type":"voice.start","seq":\#(sequence)\#(selection)}"#))
                        LinkStage.voice.log("speech_start")
                    }
                    guard microphoneID == turn else { break captureLoop }
                    try await ws.send(.data(pcm))
                    if gate.finished || microphoneID != turn { break captureLoop }
                }
            }
        } catch {
            guard connectionID == id else { return }
            if error is VoiceAudio.Failure || !gate.started {
                stopVoice("Microfono non disponibile. Riprova.")
            } else {
                fail(id, LinkFailure(.voice, error: error, socket: ws).message)
                return
            }
        }
        guard connectionID == id, gate.started else { return }
        let cancelled = microphoneID != turn
        if !cancelled {
            audio.closeInput()
            microphoneID = nil
            voiceLevel = 0
            voiceState = .thinking
        }
        do {
            let type = cancelled ? "voice.cancel" : "voice.end"
            try await ws.send(.string("{\"type\":\"\(type)\"}"))
            LinkStage.voice.log(cancelled ? "cancel" : "speech_end")
        } catch {
            fail(id, LinkFailure(.voice, error: error, socket: ws).message)
        }
    }

    func stopVoice(_ reason: String = "") {
        guard voiceActive else { return }
        voiceActive = false
        microphoneID = nil
        if !voiceTurn {
            capture?.cancel()
            capture = nil
        }
        audio.stop()
        voiceState = .idle
        voiceLevel = 0
        voiceNotice = reason
        LinkStage.voice.log("stopped")
    }

    private func resumeIfReady() {
        guard voiceActive, !isWaiting, audio.queued == 0, let id = connectionID else { return }
        audio.closeOutput()
        voiceLevel = 0
        voiceState = .idle
        beginListening(id, afterPlayback: true)
    }

    private func playVoice(_ data: Data) throws {
        guard voiceTurn, isWaiting, receivedResult, hasTranscript,
              !data.isEmpty, data.count <= 8192, data.count.isMultiple(of: 2)
        else { throw URLError(.badServerResponse) }
        guard voiceActive else { return }
        do {
            try audio.enqueue(data) { [weak self] level in
                guard let self else { return }
                self.voiceLevel = level
                if self.isWaiting && self.audio.queued == 0 {
                    LinkStage.voice.log("playback_queue_empty")
                }
                self.resumeIfReady()
            }
            receivedAudio = true
            startPlayback(final: false)
        } catch {
            stopVoice("Audio non disponibile. Leggi la risposta in chat.")
        }
    }

    private func startPlayback(final: Bool) {
        do {
            guard let level = try audio.startIfReady(final: final) else { return }
            voiceLevel = level
            voiceState = .speaking
            LinkStage.voice.log("playing")
        } catch {
            stopVoice("Audio non disponibile. Leggi la risposta in chat.")
        }
    }

    private func consume(_ frame: URLSessionWebSocketTask.Message) throws {
        if case .data(let data) = frame {
            try playVoice(data)
            return
        }
        guard case .string(let json) = frame else { throw URLError(.badServerResponse) }
        let event = try JSONDecoder().decode(ServerEvent.self, from: Data(json.utf8))
        guard isWaiting, event.seq == sequence else { throw URLError(.badServerResponse) }
        switch event.type {
        case "transcript":
            guard voiceTurn, !hasTranscript, !receivedResult, let text = event.text else {
                throw URLError(.badServerResponse)
            }
            hasTranscript = true
            messages.append(ChatMessage(text: text, sender: .user))
            LinkStage.voice.log("transcribed")
        case "delta":
            guard !receivedResult, let delta = event.text,
                  partial.utf8.count + delta.utf8.count <= 256 * 1024 else { throw URLError(.badServerResponse) }
            if !cancelling { partial.append(delta) }
        case "history.cleared":
            partial = ""
            messages.removeAll()
            draft = ""
        case "reply":
            guard let text = event.text, !receivedResult else { throw URLError(.badServerResponse) }
            partial = ""
            if replacing { _ = messages.popLast() }
            canRegenerate = event.regenerable == true && supports("regenerate")
            LinkStage.receiveText.log("reply")
            messages.append(ChatMessage(text: text, sender: .nova))
            if let question = event.followup, !question.isEmpty {
                messages.append(ChatMessage(text: question, sender: .nova))
            }
            receivedResult = true
        case "error":
            partial = ""
            LinkStage.receiveText.log("server_error")
            if voiceTurn {
                switch event.code {
                case "no_speech", "cancelled": break
                case "generation_failed": stopVoice("Nova non ha potuto rispondere. Riprova.")
                case "audio_unavailable": stopVoice("Audio non disponibile. Leggi la risposta in chat.")
                default: stopVoice("Non riesco a trascrivere la voce. Riprova.")
                }
            } else {
                notice = event.code == "cancelled" ? "Risposta interrotta." : "Nova non ha potuto rispondere."
                canRegenerate = replacing && event.code != "unavailable"
            }
            receivedResult = true
        case "done":
            guard receivedResult else { throw URLError(.badServerResponse) }
            LinkStage.receiveText.log("done")
            if messages.count > 160 {
                messages.removeFirst(messages.count - 160)
            }
            sender = nil
            cancelling = false
            replacing = false
            sequence += 1
            isWaiting = false
            if voiceTurn {
                capture = nil
                voiceTurn = false
                if voiceActive && receivedAudio { startPlayback(final: true) }
                if hasTranscript && !receivedAudio { stopVoice("Leggi la risposta in chat.") }
                resumeIfReady()
            }
        default:
            throw URLError(.badServerResponse)
        }
    }
}
