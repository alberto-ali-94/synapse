// iOS 16+. Instantiate with a fixed, trusted endpoint from app configuration.
import Foundation
import LocalAuthentication
import Security
import CryptoKit

@MainActor
final class NovaAccess {
    enum Failure: Error { case unavailable, key, invalidChallenge, locked }
    private let tag = Data("synapse.nova.mobile.v1".utf8)
    private let endpoint: URL
    private(set) var capabilities: SessionReady?
    private var transport: URLSession?
    private var socket: URLSessionWebSocketTask?
    private var authentication: LAContext?

    init(endpoint: URL) throws {
        guard endpoint.scheme == "wss", endpoint.host != nil,
              endpoint.path == "/v1/session", endpoint.query == nil,
              endpoint.user == nil, endpoint.password == nil, endpoint.fragment == nil
        else { throw Failure.unavailable }
        self.endpoint = endpoint
    }

    private func faceContext() throws -> LAContext {
        let context = LAContext()
        context.localizedFallbackTitle = ""
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &error) else {
            throw error ?? Failure.unavailable as NSError
        }
        guard context.biometryType == .faceID else { throw Failure.unavailable }
        return context
    }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassKey,
         kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
         kSecAttrKeyClass as String: kSecAttrKeyClassPrivate,
         kSecAttrApplicationTag as String: tag,
         kSecAttrTokenID as String: kSecAttrTokenIDSecureEnclave]
    }

    private func keys(using context: LAContext) throws -> [SecKey] {
        var lookup = query
        lookup[kSecReturnRef as String] = true
        lookup[kSecMatchLimit as String] = kSecMatchLimitAll
        lookup[kSecUseAuthenticationContext as String] = context
        var item: CFTypeRef?
        let status = SecItemCopyMatching(lookup as CFDictionary, &item)
        if status == errSecItemNotFound { return [] }
        guard status == errSecSuccess else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status))
        }
        guard let keys = item as? [SecKey] else { throw Failure.key }
        return keys
    }

    private func publicBytes(_ key: SecKey) throws -> Data {
        guard let pub = SecKeyCopyPublicKey(key),
              let bytes = SecKeyCopyExternalRepresentation(pub, nil) as Data?
        else { throw Failure.key }
        return bytes
    }

    private func pairedKey(context: LAContext, nonce: Data, hint: Data?) throws -> SecKey {
        let candidates = try keys(using: context)
        LinkStage.secureEnclave.log("candidates", code: candidates.count)
        // Older servers omit the hint. Never guess between multiple keys.
        if hint == nil, candidates.count == 1 { return candidates[0] }
        if let hint {
            for key in candidates {
                guard let bytes = try? publicBytes(key) else { continue }
                if Data(SHA256.hash(data: nonce + bytes)) == hint { return key }
            }
        }
        LinkStage.secureEnclave.log("no_matching_key")
        throw Failure.key
    }

    // Only during initial setup. Display these values for local administrator pairing.
    func createPairing() async throws -> (publicKey: String, fingerprint: String) {
        let context = try faceContext()
        authentication = context
        defer {
            context.invalidate()
            if authentication === context { authentication = nil }
        }
        guard try await context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
            localizedReason: "Associa questo iPhone a Nova"), authentication === context else { throw Failure.locked }
        let existing = try keys(using: context)
        guard existing.count <= 1 else { throw Failure.key }
        let bytes = try publicBytes(existing.first ?? createKey())
        return (bytes.base64EncodedString(), SHA256.hash(data: bytes).map { String(format:"%02x", $0) }.joined())
    }

    private func createKey() throws -> SecKey {
        var error: Unmanaged<CFError>?
        guard let access = SecAccessControlCreateWithFlags(nil,
            kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly,
            [.privateKeyUsage, .biometryCurrentSet], &error) else { throw Failure.key }
        let attributes: [String: Any] = [
            kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
            kSecAttrKeySizeInBits as String: 256,
            kSecAttrTokenID as String: kSecAttrTokenIDSecureEnclave,
            kSecPrivateKeyAttrs as String: [
                kSecAttrIsPermanent as String: true,
                kSecAttrApplicationTag as String: tag,
                kSecAttrAccessControl as String: access] as [String: Any]]
        guard let key = SecKeyCreateRandomKey(attributes as CFDictionary, &error) else { throw Failure.key }
        return key
    }

    func lock() {
        capabilities = nil
        authentication?.invalidate()
        authentication = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        transport?.invalidateAndCancel()
        transport = nil
    }

    // Read only public key material without triggering authentication. The key
    // used for signing is fetched again with the successful Face ID context.
    func localPublicKeys() throws -> [Data] {
        let context = LAContext()
        context.interactionNotAllowed = true
        defer { context.invalidate() }
        return try keys(using: context).compactMap { try? publicBytes($0) }
    }

    // An automatic attempt must match the server's pairing before prompting.
    func unlock(automaticKeys: [Data]? = nil) async throws -> URLSessionWebSocketTask {
        lock()
        let delegate = NovaTransport(host: endpoint.host!)
        let session = delegate.makeSession()
        transport = session
        let ws = session.webSocketTask(with: endpoint)
        ws.maximumMessageSize = 256 * 1024
        socket = ws
        var stage = LinkStage.webSocket
        stage.log("start")
        ws.resume()
        do {
            let frame = try await receiveHandshake(ws)
            stage = .challenge
            guard case .string(let input) = frame, input.utf8.count < 1024
            else { throw Failure.invalidChallenge }
            let challenge = try JSONDecoder().decode(ServerChallenge.self, from: Data(input.utf8))
            guard challenge.type == "challenge", let nonce = Data(base64Encoded: challenge.nonce),
                  nonce.count == 32, socket === ws else { throw Failure.invalidChallenge }
            let hint = challenge.keyHint.flatMap { Data(base64Encoded: $0) }
            guard challenge.keyHint == nil || hint?.count == 32 else { throw Failure.invalidChallenge }
            stage.log("validated")
            if let automaticKeys {
                stage = .secureEnclave
                guard let hint, automaticKeys.contains(where: {
                    Data(SHA256.hash(data: nonce + $0)) == hint
                }) else {
                    stage.log("automatic_pairing_not_found")
                    throw Failure.key
                }
                stage.log("automatic_pairing_matched")
            }
            stage = .faceID
            stage.log("start")
            let context = try faceContext()
            authentication = context
            defer {
                context.invalidate()
                if authentication === context { authentication = nil }
            }
            guard try await context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
                localizedReason: "Sblocca il profilo Alberto su Nova"), socket === ws
            else { throw Failure.locked }
            stage.log("ok")
            stage = .secureEnclave
            let key = try pairedKey(context: context, nonce: nonce, hint: hint)
            stage.log("ok")
            stage = .signature
            let bytes = Data("Nova/v1/alberto/unlock\0".utf8) + nonce
            var error: Unmanaged<CFError>?
            guard let sig = SecKeyCreateSignature(key, .ecdsaSignatureMessageX962SHA256,
                bytes as CFData, &error) as Data? else {
                if let error { throw error.takeRetainedValue() }
                throw Failure.key
            }
            stage.log("ok")
            stage = .authentication
            let proof = try JSONEncoder().encode(["type":"unlock", "signature":sig.base64EncodedString()])
            try await ws.send(.string(String(decoding: proof, as: UTF8.self)))
            stage.log("sent")
            stage = .ready
            guard case .string(let output) = try await receiveHandshake(ws),
                  output.utf8.count < 1024, socket === ws else { throw Failure.locked }
            let ready = try JSONDecoder().decode(SessionReady.self, from: Data(output.utf8))
            guard ready.type == "ready", ready.profile == "alberto" else { throw Failure.locked }
            stage.log("ok")
            capabilities = ready
            return ws
        } catch {
            let failure = LinkFailure(stage == .webSocket ? delegate.stage : stage, error: error, socket: ws)
            if socket === ws { lock() }
            throw failure
        }
    }

    // A socket may open without the server ever sending its application frames.
    private func receiveHandshake(_ ws: URLSessionWebSocketTask) async throws -> URLSessionWebSocketTask.Message {
        let deadline = Task {
            try await Task.sleep(for: .seconds(20))
            ws.cancel(with: .goingAway, reason: nil)
        }
        defer { deadline.cancel() }
        return try await ws.receive()
    }
}
