# NovaLab for iPhone

NovaLab uses the [Nova mobile service](../../nova_service/README.md) for Italian text and continuous voice conversations. The iPhone handles Face ID, signing, audio capture and playback. The server owns the mobile memory archive.

## Home screen

<p align="center">
  <img src="../../docs/images/vespro.jpg" width="36%" alt="Nova on iPhone with amber and pink veils around the luminous star on a near-black background">
</p>

The Vespro theme combines the desktop gradient and veils with the iPhone star, rays and sparks. Tap **AA** in the upper-right corner to open the profile.

## Prepare a local build

Use Xcode with the Metal toolchain and the iOS SDK required by [the project](NovaLab.xcodeproj/project.xcproj). Use a physical iPhone with Face ID for enrollment. The simulator is useful for builds and layout.

1. Prepare the [Python environment and credentials](../../nova_service/README.md#install-separately) on the Mac.
2. Choose a stable server name reachable from the iPhone. The server certificate must include this DNS name. For an existing mkcert installation on the server Mac, run the following from `nova/`. Use the CA that actually signed the certificate.
3. Open `NovaLab.xcodeproj`, check the signing team and select the iPhone. Build after creating both local resources.

```sh
HOST="$(scutil --get LocalHostName).local"
CA="$(mkcert -CAROOT)/rootCA.pem"
APP=ios/NovaLab/NovaLab
openssl verify -purpose sslserver -verify_hostname "$HOST" -CAfile "$CA" .private/mobile/tls/server.pem &&
openssl x509 -in "$CA" -outform DER -out "$APP/NovaMobileCA.cer" &&
printf 'wss://%s:8765/v1/session\n' "$HOST" > "$APP/NovaServer.txt"
```

Both resources are local and excluded from Git. The app reads the endpoint from its signed bundle and validates the server name and chain against the bundled public CA. Rebuild when changing the endpoint or CA. Keep the server and CA private keys off the phone. For a different issuer, export its **public** CA in DER format and provide the matching WSS URL in the text file.

## First connection

1. Open **AA → Associazione iPhone → Associa iPhone** and complete Face ID.
2. Compare the fingerprint with the administrator and [pair the public key locally](../../nova_service/README.md#pair-and-run). Start the mobile service.
3. Allow local network access and tap **Connetti** in the profile. Future launches check the server challenge against the device’s public keys before prompting for Face ID.

### Finding the connection controls

```mermaid
flowchart TD
    Open[Open NovaLab] --> Unlock[Server challenge and Face ID]
    Unlock -->|Connected| Home[Chat or continuous voice]
    Unlock -->|Connection failed| Choice{Choose an action}
    Choice -->|Riprova| Unlock
    Choice -->|Continua offline| Offline[Disconnected home]
    Unlock -->|Annulla connessione| Offline
    Offline -->|AA · Connetti| Unlock
```

<p align="center">
  <img src="../../docs/images/iphone-profile.jpg" width="32%" alt="Profile sheet with Connetti and the collapsed Associazione iPhone section">
  <img src="../../docs/images/iphone-chat.jpg" width="32%" alt="Disconnected chat sheet showing the drag handle and the prompt to open the profile">
</p>

Both views show a disconnected phone. On the left, **Connetti** retries an existing pairing. On the right, **Apri il profilo per connetterti** means you can swipe down from the handle and tap **AA**. After connecting, send a short message in chat to check the session.

## Daily use

The **NOVA** cover stays visible while Face ID and the server confirm access. After two seconds it shows progress. After five seconds, tap **Annulla connessione** to return home. If the connection fails, choose **Riprova** or **Continua offline**. Both preserve the pairing.

| Control | Behavior |
|---|---|
| **AA** | Check status, retry a connection or disconnect. Open **Impostazioni** for voice, playback speed, haptics, energy saving, memory and privacy. Disconnect clears the visible session and keeps the pairing. |
| Speech bubble | Open chat. Tap the transcript or **Fine** to hide the keyboard. Dismissing chat preserves the draft for the current session. |
| Microphone | Start [continuous voice](../../nova_service/README.md#continuous-voice-on-iphone). The star moves to the center for the whole conversation. Pause after each question. |
| Square stop button | Stop capture or playback. The star rises and the greeting fades back in. Opening chat or the profile also ends continuous mode. |

### Chat and settings

Replies appear as they arrive. Use Stop during generation or **Rigenera** on an eligible reply. The completed message renders Markdown. Hold a message and choose **Copia** to copy it locally for two minutes.

Open **AA → Impostazioni** to manage these preferences.

| Section | Action |
|---|---|
| **Voce** | Choose Achernar or Charon and set playback speed from 0.75× to 1.5×. |
| **Interfaccia** | Toggle haptics or select 30 fps for animations. |
| **Memoria** | Use **Mostra i ricordi in chat** to list saved memories. Request an edit or deletion in chat and confirm the proposal. |
| **Privacy** | Choose **Chiudi sessione e svuota chat** to disconnect and clear the conversation and draft. Saved memories stay on the server. |
| **Informazioni** | Check the app, backend and protocol versions. |

Leaving the app, locking the phone or session expiry triggers a fresh unlock on return. For connection diagnostics, filter the Xcode console for `NovaLink` and follow the [service guide](../../nova_service/README.md#ios-integration).

## Navigation tests

From `nova/ios/NovaLab/`, run the [navigation tests](NovaLabUITests/NavigationTests.swift) on an unpaired simulator. Select an installed simulator name in the destination.

```sh
xcodebuild -project NovaLab.xcodeproj -scheme NovaLab \
  -destination 'platform=iOS Simulator,name=iPhone 17e' test
```

## Proposed implementations

- [ ] Add a voice preview beside the voice selector.
- [ ] Add search within the current chat.
- [ ] Add a dedicated memory browser with confirmation for edits and deletions.
