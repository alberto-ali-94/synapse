import Foundation
import Security
import Synchronization

nonisolated enum LinkStage: String {
    case dns, localNetwork, tcp, tls, webSocket, challenge, faceID, secureEnclave
    case signature, authentication, ready, sendText, receiveText
    case voice

    func log(_ event: String, code: Int = 0) {
        #if DEBUG
        // Only fixed stage/event names and numeric status codes. Never log frames or NSError.userInfo.
        print("NovaLink stage=\(rawValue) event=\(event) code=\(code)")
        #endif
    }

    var message: String {
        switch self {
        case .voice: "Conversazione vocale interrotta. Riprova."
        case .dns: "Nome del Mac non trovato. Verifica che entrambi siano sulla stessa rete."
        case .localNetwork: "Rete locale non disponibile. Controlla Wi-Fi e il permesso Rete locale di NovaLab."
        case .tcp: "Mac non raggiungibile. Verifica che Nova sia in ascolto e il Mac sia attivo."
        case .tls: "Connessione sicura non riuscita. Controlla il certificato di Nova e la data del dispositivo."
        case .webSocket: "Il server non ha aperto il canale di Nova."
        case .challenge: "Richiesta di accesso del server assente o non valida. Riprova."
        case .faceID: "Face ID non disponibile o non completato. Sblocca l’iPhone e riprova."
        case .secureEnclave: "Chiave dell’iPhone non disponibile. Verifica l’associazione prima di ripetere la configurazione."
        case .signature: "L’iPhone non ha potuto firmare la richiesta. Riprova."
        case .authentication: "Accesso rifiutato o scaduto. Riprova e verifica l’associazione."
        case .ready: "Nova non ha confermato l’apertura della sessione. Riprova."
        case .sendText: "Invio non confermato. Riconnettiti."
        case .receiveText: "Sessione interrotta o risposta incompleta. Riconnettiti."
        }
    }
}

nonisolated final class NovaTransport: NSObject, URLSessionWebSocketDelegate {
    private let current = Mutex<LinkStage>(.webSocket)
    var stage: LinkStage { current.withLock { $0 } }
    private let host: String
    init(host: String) { self.host = host }

    func makeSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.tlsMinimumSupportedProtocolVersion = .TLSv13
        config.tlsMaximumSupportedProtocolVersion = .TLSv13
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 15
        return URLSession(configuration: config, delegate: self, delegateQueue: nil)
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        current.withLock { $0 = .tls }
        let space = challenge.protectionSpace
        guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              space.host.lowercased() == host.lowercased(), let trust = space.serverTrust,
              let url = Bundle.main.url(forResource: "NovaMobileCA", withExtension: "cer"),
              let data = try? Data(contentsOf: url),
              let ca = SecCertificateCreateWithData(nil, data as CFData),
              SecTrustSetPolicies(trust, SecPolicyCreateSSL(true, host as CFString)) == errSecSuccess,
              SecTrustSetAnchorCertificates(trust, [ca] as CFArray) == errSecSuccess,
              SecTrustSetAnchorCertificatesOnly(trust, true) == errSecSuccess else {
            LinkStage.tls.log("configuration_failed")
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        var error: CFError?
        guard SecTrustEvaluateWithError(trust, &error) else {
            LinkStage.tls.log("trust_failed", code: error.map(CFErrorGetCode) ?? 0)
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        current.withLock { $0 = .webSocket }
        LinkStage.tls.log("verified")
        completionHandler(.useCredential, URLCredential(trust: trust))
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol protocol: String?) {
        current.withLock { $0 = .challenge }
        LinkStage.webSocket.log("open")
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    didFinishCollecting metrics: URLSessionTaskMetrics) {
        for transaction in metrics.transactionMetrics {
            if transaction.domainLookupEndDate != nil { LinkStage.dns.log("lookup_finished") }
            if transaction.secureConnectionStartDate != nil { LinkStage.tcp.log("connected") }
            if transaction.secureConnectionEndDate != nil { LinkStage.tls.log("handshake_finished") }
        }
    }
}

nonisolated struct LinkFailure: Error {
    let message: String

    init(_ stage: LinkStage, error: Error, socket: URLSessionWebSocketTask? = nil) {
        let ns = error as NSError
        var cause = stage
        let close = socket?.closeCode.rawValue ?? 0
        if let urlError = error as? URLError {
            switch urlError.code {
            case .cannotFindHost, .dnsLookupFailed: cause = .dns
            case .notConnectedToInternet, .dataNotAllowed, .internationalRoamingOff: cause = .localNetwork
            case .cannotConnectToHost: cause = .tcp
            case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
                 .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid, .appTransportSecurityRequiresSecureConnection:
                cause = .tls
            case .timedOut where stage == .webSocket: cause = .tcp
            default: break
            }
        }
        if stage == .ready && close == 1008 { cause = .authentication }
        cause.log("failed", code: ns.code)
        if let status = (socket?.response as? HTTPURLResponse)?.statusCode {
            LinkStage.webSocket.log("http", code: status)
        }
        if close != 0 { cause.log("closed", code: close) }
        switch close {
        case 1013: message = "Nova è già in uso. Chiudi l’altra sessione e riprova."
        case 1011: message = "Errore del servizio Nova sul Mac. Riprova."
        case 1008 where stage == .receiveText: message = "Sessione scaduta o chiusa da Nova. Riconnettiti."
        default: message = cause.message
        }
    }
}
