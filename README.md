# Synapse

<p align="center">
  <a href="nova/README.md"><img src="nova/ios/NovaLab/NovaLab/Assets.xcassets/AppIcon.appiconset/Nova.png" width="96" height="96" alt="Nova"></a>
  <a href="cerberus/README.md"><img src="docs/images/cerberus.png" width="96" height="96" alt="Cerberus"></a>
  <a href="atlas/README.md"><img src="docs/images/atlas.png" width="96" height="96" alt="Atlas"></a>
</p>

Synapse brings together an Italian voice and text assistant, a motion recorder for Raspberry Pi and a local event archive. Each component runs independently. Choose the guide for the device you want to set up.

| I want to… | Start here | Where it runs |
|---|---|---|
| Talk to Nova or type a message on a Mac | [Nova desktop](nova/README.md#desktop-quick-start) | Apple Silicon, Python 3.12 |
| Use Face ID, chat and continuous voice on an iPhone | [NovaLab](nova/ios/NovaLab/README.md) and [mobile service](nova/nova_service/README.md) | iPhone and a private Python server |
| Record motion clips and recognize faces locally | [Cerberus](cerberus/README.md#installation) | Raspberry Pi OS, RTSP and ONVIF camera |
| Store an event with its video and metadata | [Atlas](atlas/README.md#quick-start) | Python 3.14, FastAPI and SQLite |

## How the components work together

```mermaid
flowchart LR
    Camera -->|RTSP and ONVIF| Cerberus
    Cerberus -->|MP4 and SQLite queue| Uploader
    Uploader -->|HTTPS PUT| Atlas
    iPhone <-->|WSS| Mobile[Nova mobile service]
    Mobile --> MobileMemory[Mobile archive]
    Mac[Nova desktop] --> DesktopMemory[Desktop archive]
```

**Camera events.** Start [Atlas](atlas/README.md#quick-start) behind a private HTTPS endpoint. Then [launch both Cerberus processes](cerberus/README.md#camera-setup-and-launch). The recorder commits the event locally and wakes the uploader. The uploader reads SQLite and sends the clip and metadata using the [Atlas contract](atlas/README.md#upload-contract). Repeating an identical upload preserves the original event.

**Conversations.** Nova desktop and the mobile service share [Python modules](nova/nova_core/). Each maintains its own history and memory archive. The paired iPhone uses one authenticated session for chat and voice over WSS with TLS 1.3.

## Data and access

- **Nova** uses cloud services for speech, conversation and memory processing. Review [data flows](nova/README.md#privacy-and-storage) before providing credentials. Desktop speaker verification is optional. NovaLab requires a locally paired iPhone.
- **Cerberus** keeps camera credentials, reference photos, face galleries, recordings and its database on the recorder. See [recovery instructions](cerberus/docs/raspberry-pi-recovery.md).
- **Atlas** stores uploaded metadata and video. Bind the HTTP service to loopback and route private HTTPS traffic through a reverse proxy.

Keep local configuration, credentials, signing files and personal archives outside Git. Back them up separately.

## Checks

Run each command from the indicated directory after following that component’s setup guide.

| Directory | Command | Coverage |
|---|---|---|
| `nova/` | `~/.venvs/nova-mobile/bin/python -B -m unittest nova_service.test_server` | WSS, device proofs, text and audio turns |
| `nova/ios/NovaLab/` | `xcodebuild -project NovaLab.xcodeproj -scheme NovaLab -destination 'generic/platform=iOS Simulator' build` | SwiftUI and Metal build |
| `cerberus/` | `make test` | Metadata validation and SQLite event recovery |
| `cerberus/` on Linux | `make test-notification` | Unix datagram delivery and recovery scenarios |
| `atlas/` | `.venv/bin/python -m unittest discover -s tests` | Upload, storage, migration and internal reads |

## Proposed implementations

- [ ] Connect Nova to Atlas so users can ask about the latest camera event.
- [ ] Add an integration test that queues a synthetic clip, delivers it to Atlas and verifies an identical retry.
