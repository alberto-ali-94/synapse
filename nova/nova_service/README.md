# Nova mobile service · v1

The mobile service handles Italian text and continuous voice conversations for [NovaLab](../ios/NovaLab/README.md). It runs headlessly, sharing [Nova’s Python modules](../nova_core/) with the Mac app. The service loads one E5 instance and uses a dedicated embedded Qdrant archive.

> [!IMPORTANT]
> Run the service on a trusted LAN or private VPN. The listener defaults to loopback. Each connection uses TLS 1.3 and a fresh signature from the locally paired device.

[Install](#install-separately) · [Pair and run](#pair-and-run) · [Troubleshooting](#ios-integration) · [Voice](#continuous-voice-on-iphone) · [Protocol](#wire-contract)

## Trust boundary

```mermaid
sequenceDiagram
    participant App as iPhone
    participant Key as Face ID and Secure Enclave
    participant N as Nova service
    participant M as Mobile memory
    App->>N: WSS /v1/session
    N-->>App: Random challenge
    App->>Key: Request biometric authorization
    Key-->>App: P-256 signature
    App->>N: Signed proof
    N->>N: Verify locally paired key and challenge
    N-->>App: Alberto session ready
    App->>N: Text or microphone audio
    N->>M: Retrieve relevant facts
    N-->>App: Text and optional speech
    App->>N: Lock or disconnect
    N->>N: Discard session and pending work
```

The [Swift client](../ios/NovaLab/NovaLab/NovaAccess.swift) creates a Secure Enclave signing key tied to the current Face ID enrollment. Face templates and passcodes stay on the phone. The backend verifies the challenge signature against the public key enrolled by the administrator. Pair a trusted build on your own phone and compare fingerprints before accepting the key. After changing Face ID enrollment, revoke the old key and pair again.

See Apple’s [Secure Enclave guide](https://developer.apple.com/documentation/security/protecting-keys-with-the-secure-enclave), [biometric access control](https://developer.apple.com/documentation/security/secaccesscontrolcreateflags/biometrycurrentset), [private key usage](https://developer.apple.com/documentation/security/secaccesscontrolcreateflags/privatekeyusage) and [App Attest overview](https://developer.apple.com/documentation/DeviceCheck/establishing-your-app-s-integrity).

## Install separately

Run the following from the `nova/` directory, with Python 3.12 and uv. Use a separate environment outside the desktop virtual environment.

```sh
uv venv --python 3.12 "$HOME/.venvs/nova-mobile"
PY="$HOME/.venvs/nova-mobile/bin/python"
```

On Apple Silicon run

```sh
uv pip install --python "$PY" -r nova_service/deploy/requirements.txt
```

On Raspberry Pi 5 with 64-bit Linux and glibc 2.36 or newer run

```sh
uv pip install --python "$PY" --torch-backend cpu --only-binary :all: -r nova_service/deploy/requirements-pi.txt
```

The Pi dependency snapshot targets ARM64. Regenerate it with `uv pip compile --python-version 3.12 --python-platform aarch64-manylinux_2_36 --torch-backend cpu --only-binary :all: nova_service/deploy/requirements.txt`.

The checkout must include the current `nova_core/` modules. Follow [the credential instructions](../INSTALL.md#online-credentials) for the backend account. Keep OpenAI and Jev keys in the ignored `nova/config.toml` or use the existing TypeSafe environment override. Google ADC and a project are required for voice. The first production start may download E5. Configure the service account's model cache before offline testing. No provider keys belong in the app.

### Test without a phone

```sh
"$PY" -B -m unittest -v nova_service.test_server
# With multilingual-e5-small already cached
HF_HUB_OFFLINE=1 NOVA_TEST_E5=1 "$PY" -B -m unittest -v nova_service.test_server
```

Tests create ephemeral certificates, signing keys and loopback listeners. The extended test runs the real storage and memory code with synthetic data and simulated cloud responses. The software key exists only inside the tests. No production pairing is required.

## Pair and run

The service account must own the pairing file, TLS private key, local `config.toml` if present, and mobile archive directory. Keep files private (mode 600) and the archive directory at mode 700. The service checks these paths before loading the model.

### First setup on a Mac

Use a stable DNS name that resolves from the phone. Keep an existing certificate and key. For a new development deployment with mkcert, run these commands from `nova/`.

```sh
HOST="$(scutil --get LocalHostName).local"
TLS=.private/mobile/tls
mkdir -p "$TLS"
if [ ! -e "$TLS/server.pem" ] && [ ! -e "$TLS/server-key.pem" ]; then
  (umask 077 && mkcert -cert-file "$TLS/server.pem" -key-file "$TLS/server-key.pem" "$HOST")
fi
```

[Prepare the app resources and sign NovaLab](../ios/NovaLab/README.md#prepare-a-local-build). On a new phone, open **AA → Associazione iPhone → Associa iPhone**. Set `PHONE_PUBLIC_KEY` to the displayed Base64 public key and independently compare `PHONE_FINGERPRINT` with the SHA-256 fingerprint on the phone. Run pairing locally under the service account only once.

```sh
"$HOME/.venvs/nova-mobile/bin/python" -m nova_service pair \
  --public-key "$PHONE_PUBLIC_KEY" --fingerprint "$PHONE_FINGERPRINT"
```

### Start the server

From `nova/`, check that `en0` is the intended private LAN interface. Inspect the address before starting the service. Omit `--host` for loopback only.

```sh
PRIVATE_IP="$(ipconfig getifaddr en0)"
echo "$PRIVATE_IP"
```

```sh
"$HOME/.venvs/nova-mobile/bin/python" -m nova_service serve \
  --host "${PRIVATE_IP:?Select a private LAN address}" --port 8765 \
  --cert .private/mobile/tls/server.pem --key .private/mobile/tls/server-key.pem
```

### Revoke or replace a phone

Run `"$PY" -m nova_service revoke` locally under the service account. Revocation invalidates active access and pending challenges. To replace a phone, revoke the previous enrollment before pairing the new device.

### Storage and backups

The server keeps the paired public key and enrollment generation in `.private/mobile/device`. Mobile memories live in `.private/mobile/memory/` and desktop memories in `.private/memory/`. Each process owns its embedded database. Stop the service before backing up the mobile directory and protect the backup with the same care as the live archive.

### Optional systemd deployment

Use [the service template](deploy/nova-mobile.service.example) as an example. Adapt paths before installation. It assumes an unprivileged `nova` account, source under `/opt/synapse/nova`, a virtual environment under `/opt/nova-venv`, and an existing writable `/opt/synapse/nova/.private/mobile` owned by that account. Run pairing as that account before enabling the unit. Place the certificate and key in `/etc/nova/`. Set `NOVA_HOST`, `GOOGLE_CLOUD_PROJECT` and `GOOGLE_APPLICATION_CREDENTIALS` in a protected `/etc/nova/mobile.env`. Keep ADC outside home directories hidden by the unit. The model cache lives under `/var/lib/nova`. After reviewing the unit, install it as `/etc/systemd/system/nova-mobile.service`, reload systemd and enable it. Restart after certificate renewal.

## iOS integration

The [NovaLab build guide](../ios/NovaLab/README.md) covers the endpoint and CA. Check that the signed app includes `NovaServer.txt` and `NovaMobileCA.cer`. The client requires WSS and TLS 1.3, verifies the server name and chain against the bundled CA and refuses redirects. If the CA changes, verify the certificate and rebuild the app with the new public CA.

On launch, NovaLab matches the server’s key hint against local public keys before prompting for Face ID. Open **AA → Connetti** to retry or **AA → Disconnetti** to end the session. Closing the chat sheet keeps the conversation open. Leaving the app, locking the phone or session expiry clears the conversation. Check the backend and protocol versions in **AA → Impostazioni → Informazioni**.

Filter the Xcode Debug console or the mobile server output for `NovaLink`. Stages cover transport, authentication and text turns. An authenticated connection produces `ready`. A successful text turn produces `reply` followed by `done` on the phone. Keep frame payloads, signatures and key material out of diagnostics.

## Continuous voice on iPhone

![After speech ends, the microphone closes. Listening resumes once the server sends done and playback ends.](../../docs/images/voice.svg)

After Face ID unlocks the profile, tap the microphone on the home screen and grant microphone access. The star stays centered throughout a conversation. Particles drift inward while listening. The veils contract and rotate inside a ring of sparks during processing. Rays and particles move outward with playback. VoiceOver exposes the current state on the stop button.

NovaLab detects speech locally in 50 ms frames and includes a short rolling buffer at the start of the utterance. A pause of about 900 ms ends the turn. The microphone closes while Nova responds. Listening resumes after the server’s `done` and the final playback callback. The transcript and reply also appear in chat.

The mobile service sends the complete spoken reply to Chirp in one text input. It then splits the synthesized audio into PCM frames of up to 8,192 bytes. NovaLab queues 300 ms of audio before playback, or starts earlier if `done` completes a shorter reply. A `playback_queue_empty` log entry means the local queue drained before `done`. It can also occur at the natural end of a reply.

Tap the square to stop listening or playback. Navigating to the profile or chat also stops continuous mode. NovaLab discards unfinished recordings and displays submitted turns in chat.

## Wire contract

### Text turn and cancellation

```mermaid
sequenceDiagram
    participant App as NovaLab
    participant S as Mobile service
    App->>S: text (seq 1)
    loop While streaming
        S-->>App: delta (seq 1)
    end
    alt Stop accepted before commit
        App->>S: turn.cancel (seq 1)
        S-->>App: error (cancelled)
    else Reply committed
        S-->>App: reply (seq 1)
    end
    S-->>App: done (seq 1)
    Note over App,S: The next turn uses seq 2
```

### Session features and frames

The `ready` frame advertises the backend release, protocol version and supported features. Enable the corresponding controls from this list. The service keeps recent turns in session history and stores confirmed memories separately.

- `turn.cancel` takes the active text sequence. Wait for `done` before sending again. A cancellation accepted before commit returns `error` with code `cancelled`. If commit has begun, the normal result wins.
- `regenerate` takes the next sequence. Only a reply marked `regenerable` can be replaced. The server reuses its previous request without replaying memory operations.
- `voice.select` enables an optional `voice` on `voice.start`, either `Achernar` (default) or `Charon`.

Open one WSS connection per conversation at `/v1/session`. Text frames carry UTF-8 JSON objects. Binary frames carry raw mono PCM16 little endian. The table shows representative frames for both directions.

| Direction | Frame | Meaning |
|---|---|---|
| Server | `{"type":"challenge","nonce":"…","key_hint":"…","expires_in":45}` | Base64 nonce (32 random bytes), valid once. The hint is Base64(SHA-256(raw nonce concatenated with X9.63 public key)), for key selection only |
| Phone | `{"type":"unlock","signature":"…"}` | Base64 DER ECDSA P-256 signature using SHA-256 |
| Server | `{"type":"ready","profile":"alberto","idle":180,"lifetime":900,"version":1,"backend":"1.1.0","features":["turn.cancel","regenerate","voice.select"]}` | Session established. Times are in seconds. |
| Phone | `{"type":"text","seq":1,"text":"Ciao"}` | Start a text turn |
| Phone | `{"type":"turn.cancel","seq":1}` | Request cancellation of the active text turn |
| Phone | `{"type":"regenerate","seq":2}` | Replace the previous eligible reply |
| Phone | `{"type":"voice.start","seq":2,"voice":"Charon"}` | Start a voice turn as an alternative to regeneration |
| Phone | Binary | 16 kHz microphone PCM. Send in real time, for example 1,600 bytes every 50 ms. |
| Phone | `{"type":"voice.end"}` | Finish the utterance |
| Phone | `{"type":"voice.cancel"}` | Discard an unfinished recording. The server returns `cancelled` and `done` for that sequence. |
| Server | `{"type":"transcript","seq":2,"text":"…"}` | Final recognized speech |
| Server | `{"type":"delta","seq":2,"text":"…"}` | Provisional text, zero or more fragments |
| Server | `{"type":"history.cleared","seq":2}` | Clear obsolete local conversation after a change |
| Server | `{"type":"reply","seq":2,"text":"…","memory":"…"}` | Final text replaces accumulated deltas. Optional `followup` contains a separate question. |
| Server | Binary | 24 kHz synthesized PCM for the current voice turn, after the final text |
| Server | `{"type":"error","seq":2,"code":"no_speech"}` | No transcription. `audio_unavailable` means keep the text even if audio failed. |
| Server | `{"type":"done","seq":2}` | The next turn can start. Wait for local audio playback to finish before recording again. |
| Phone | `{"type":"lock"}` or close | End the session, including any outstanding work |

Sign the UTF-8 bytes of `Nova/v1/alberto/unlock`, one zero byte, then the **decoded** nonce. Use `SecKeyAlgorithm.ecdsaSignatureMessageX962SHA256`. The key exported during enrollment is [X9.63 uncompressed](https://developer.apple.com/documentation/Security/SecKeyCopyExternalRepresentation%28_%3A_%3A%29), 65 bytes. Fingerprints are lowercase hexadecimal SHA-256 of those public bytes.

Sequence numbers start at 1 on each connection. Wait for `done` before incrementing the sequence and starting the next turn. For diagnostics, close code 1008 indicates a locked or rejected connection, 1013 an occupied service and 1011 a service error.

Audio goes to Chirp STT, selected context and conversation to Luna, write screening to Jev, and voice replies to Chirp TTS. The application stores no audio files. Like the desktop, the service uses a local vector archive and requires explicit confirmation for edits and deletions. The personal session authorizes whoever is holding the unlocked phone.

## Proposed implementations

- [ ] Add a pairing status command that prints the enrolled device fingerprint.
- [ ] Add an authenticated read-only operation to browse saved memories from NovaLab.
- [ ] Add an integration test covering voice selection and playback with the iOS client.
