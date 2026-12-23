<p align="center">
  <img src="ios/NovaLab/NovaLab/Assets.xcassets/AppIcon.appiconset/Nova.png" width="160" height="160" alt="A white star surrounded by amber and pink ribbons">
</p>

<h1 align="center">NOVA</h1>

Nova is the Italian voice and text assistant in [Synapse](../README.md). Run it on a Mac or connect the [NovaLab iPhone app](ios/NovaLab/README.md) to a private [mobile service](nova_service/README.md).

| Mode | Identity | Conversation and memory |
|---|---|---|
| Mac voice | Owner by default, optional speaker verification | Desktop archive |
| Mac silent chat | Separate text session | Conversation context for the current chat |
| NovaLab voice and text | Face ID and a paired Secure Enclave key | Shared mobile session and separate mobile archive |

## Desktop preview

| Ready | Listening | Silent chat |
|:---:|:---:|:---:|
| ![Home with the microphone centered between chat and profile](docs/images/home.png) | ![Ti ascolto with input level and a square stop button](docs/images/listen.png) | ![Italian example chat about rainbows with personal memory off](docs/images/chat.png) |

These previews use the desktop HTML with sample data. The square replaces the microphone during a conversation. In silent chat, **Memoria disattivata** confirms that personal voice memory is off.

[See Vespro and the iPhone controls](ios/NovaLab/README.md#home-screen) · [Find the desktop controls](#desktop-controls)

## Desktop quick start

The default voice session uses the owner profile. On a shared Mac, launch with `--verify-voice` to require a speaker match before opening personal memory.

Follow the [installation guide](INSTALL.md) to set up Python, local models, audio devices and cloud credentials. From the `nova/` directory, choose one launch mode.

| Mode | Command |
|---|---|
| Personal voice session | `.venv/bin/python nova.py` |
| Verify the speaker before opening memory | `.venv/bin/python nova.py --verify-voice` |
| Show timings, memory decisions and token usage | `.venv/bin/python nova.py --verbose` |
| Verify the speaker and show diagnostics | `.venv/bin/python nova.py --verify-voice --verbose` |

The optional `online` argument selects the same backend. Nova prepares the models automatically. Once ready, press the microphone to begin. If preparation fails, correct the reported problem and select **Riprova**.

## Desktop controls

The Vespro star responds to listening, processing and playback. During speech, Nova highlights the current word in amber and scrolls the caption through three lines. The interface estimates word timing from the audio stream, so highlighting can drift.

**Preview the animation on macOS** by opening [the same HTML file the app loads](nova_core/desktop/ui/nova-window.html) from a local checkout.

```sh
open nova_core/desktop/ui/nova-window.html
```

The browser shows the star and the initial **Caricamento** screen. Launch the Python app for live captions, microphone input, profile status and chat.

| Where | Control | What it does |
|---|---|---|
| Upper right | Compact view | Shrinks the window to a bar. Expand it to resume captions at the current playback position. |
| Lower left | Speech bubble | Opens **Scrivi a Nova** while idle or the transcript during a voice session. |
| Bottom center | Microphone / Stop | Starts a conversation or stops listening and playback. |
| Lower right | **Profilo vocale** | Shows the active profile, voice and memory status. Enrollment appears when verification is enabled. |
| Keyboard | **Esc** | Closes the open panel, or stops the conversation if no panel is open. |

## Silent chat

Select **Scrivi a Nova** in the lower left. Press Enter to send, Shift+Enter for a line break, or use the arrow button. During a spoken session, open the transcript and select **Termina voce e scrivi** to stop audio and start a separate chat. The square button in the text field cancels a pending reply. Failed or cancelled messages return to the editor.

Typed turns go directly to the configured GPT service. Silent chat keeps its own context. Closing the panel preserves the conversation. **Nuova chat**, starting voice or enrolling a profile clears the local chat and its continuation.

## Nova on iPhone

1. [Install the mobile service](nova_service/README.md#install-separately) and [prepare the signed app](ios/NovaLab/README.md#prepare-a-local-build).
2. Open **AA → Associazione iPhone** and [pair the device locally](nova_service/README.md#pair-and-run).
3. After Face ID, open chat or tap the microphone. Both modes use the same mobile conversation. In **AA → Impostazioni**, choose a voice, adjust playback or select **Mostra i ricordi in chat**.

See [daily use](ios/NovaLab/README.md#daily-use) for keyboard controls, regeneration and session privacy.

## Voice and memory

A spoken turn starts with local speech detection, streams audio to Chirp and prepares a reply using the active identity and conversation context. Nova can answer memory commands locally. Other questions go to GPT, and the reply is spoken with Achernar.

| Task | Guide |
|---|---|
| Trace audio, model calls and local time context | [Voice pipeline](docs/desktop.md#voice-pipeline) |
| Enroll the owner and understand guest access | [Speaker verification](docs/desktop.md#speaker-verification) |
| Understand what can be saved and recalled | [Personal memory](docs/desktop.md#personal-memory) |
| Inspect, correct or remove stored facts | [Review, edit and delete](docs/desktop.md#review-edit-and-delete) |

## Privacy and storage

![Desktop voice and the mobile service use separate memory archives. Mac silent chat keeps its own conversation context.](../docs/images/nova-memory.svg)

The table describes the Mac app. See [mobile storage and access](nova_service/README.md#pair-and-run) for NovaLab.

| Destination | Data and purpose |
|---|---|
| Mac | Speaker embeddings, E5 inference, local Qdrant archive and session state. Enrollment audio stays local. |
| Google Cloud | Microphone audio for Chirp transcription and reply text for Achernar speech synthesis. |
| OpenAI | Conversation, current context, selected excerpts, extraction requests and session summaries. |
| TypeSafe | Text screened by Jev, potentially including the previous two messages. |

### Local files

| Location | Contents |
|---|---|
| `.private/speaker/` | Owner voice profile and speaker-model assets |
| `.private/memory/` | Persistent personal-memory database |
| `.private/audio/` | Local Chirp probe output and legacy recordings |
| `config.toml` | Private API configuration |

These paths are excluded from version control. Close Nova before backing up `.private/` and protect the files with the Mac account and disk security settings.

Nova skips exact text duplicates. Use the memory review commands to check saved facts and confirm changes.

## Diagnostics

Normal terminal output reports readiness, API calls, successful writes and errors. The window shows the current identity and memory state. Use `--verbose` to inspect retrieval counts, model timings, token usage, the local clock and audio interruptions.

<details>
<summary>Audio capture and playback</summary>

Nova streams 16 kHz mono PCM16 to Chirp 3 through the European Speech-to-Text V2 endpoint. Detection includes a short pre-roll and ends the utterance after 0.6 seconds of silence. Final recognition results determine the text sent to the conversation engine.

Nova sends complete response sentences to Google Cloud Text-to-Speech and buffers the first audio chunks for playback. Stop cancels playback and the active speech stream. The session worker coordinates preparation, enrollment and conversation. A separate worker evaluates memory writes.

</details>

## Code map

Start with [`run_turn()`](nova.py) for a spoken turn on Mac or [`server.py`](nova_service/server.py) for an iPhone connection. Both use the same conversation, speech and memory modules.

```text
nova/
├── nova.py              macOS entry point
├── nova_core/
│   ├── desktop/         Window, pipeline, macOS launcher and ui/ resources
│   ├── conversation/    Prompts, clock, GPT and session history
│   ├── memory/          Persistent personal memory
│   ├── speech/          Capture, transcription, synthesis and playback
│   └── identity/        Optional speaker verification
├── nova_service/        Mobile backend, protocol tests and deploy/ files
└── ios/                 NovaLab SwiftUI and Metal project
```

| To work on | Start here |
|---|---|
| Desktop window and controls | [App](nova_core/desktop/app.py) · [Vespro UI](nova_core/desktop/ui/nova-window.html) · [Settings](nova_core/desktop/config.py) |
| Voice turn and speaker checks | [Pipeline](nova_core/desktop/pipeline.py) · [Session identity](nova_core/identity/voice_turn.py) · [Speaker models](nova_core/identity/speaker.py) |
| Audio input and output | [Voice activity](nova_core/speech/vad.py) · [Transcription](nova_core/speech/transcription.py) · [Chirp](nova_core/speech/chirp.py) · [Playback](nova_core/speech/audio.py) |
| Model responses | [Turn context](nova_core/conversation/context.py) · [GPT](nova_core/conversation/gpt_backend.py) · [Conversation history](nova_core/conversation/conversation_memory.py) |
| Personal facts | [Storage](nova_core/memory/persistent_memory.py) · [Recall](nova_core/memory/recall.py) · [Extraction](nova_core/memory/memory_extraction.py) · [Edits](nova_core/memory/memory_changes.py) |
| iPhone sessions | [Authentication](nova_service/auth.py) · [Runtime](nova_service/engine.py) · [iPhone client](ios/NovaLab/README.md) · [Deployment](nova_service/deploy/) |

## Validation and development

From `nova/`, run the [mobile contract tests](nova_service/test_server.py) with the [service environment](nova_service/README.md#install-separately).

```sh
~/.venvs/nova-mobile/bin/python -B -m unittest nova_service.test_server
```

For the Mac, check both launch modes. Start a voice session, open the transcript, switch to silent chat and use **Nuova chat** to verify that the editor and history reset. With speaker verification enabled, check the displayed identity before testing memory commands.

## Planned implementations

- [ ] Add wake word activation for desktop voice sessions.
- [ ] Add external tool execution with explicit confirmation for actions.
- [ ] Let Nova answer questions about events stored in Atlas.
- [ ] Add remote access to Nova.
