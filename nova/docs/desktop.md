# Desktop voice and memory

[Back to Nova](../README.md) · [Installation](../INSTALL.md)

## Voice pipeline

Nova starts transcribing while you speak. Once the transcript is final, the backend checks access and selects relevant facts locally. For an ordinary personal turn, the assistant can start answering while a separate worker evaluates whether there is anything worth saving.

```mermaid
sequenceDiagram
    actor U as Speaker
    participant N as Nova
    participant C as Chirp
    participant M as Local memory
    participant L as Luna
    participant W as Write worker
    U->>N: Speak
    N->>C: Stream microphone audio
    C-->>N: Final transcript
    opt Profile has memory access
        N->>M: Search with E5
        M-->>N: Relevant facts, if any
    end
    par Generate and speak
        N->>L: Question and current context
        loop Complete sentences
            L-->>N: Reply text
            N->>C: Synthesize sentence
            C-->>N: Audio chunks
            N-->>U: Playback and captions
        end
    and Evaluate an eligible personal statement
        N->>W: Screen for new information
        W-->>N: Proposed facts or no change
    end
    opt Complete reply and validated new facts
        N->>M: Commit eligible writes
    end
```

Identity questions and memory commands can return a local reply before conversation generation. During streaming, Nova validates the completed text before accepting it into history. Audio playback may still be in progress.

### Runtime

| Component | Runtime |
|---|---|
| Conversation | GPT-6 Luna API |
| Memory | Local retrieval, Jev write screening, Luna structured extraction |
| Transcription | Google Cloud Speech-to-Text V2 (Chirp 3) |
| Speech | Google Cloud Chirp 3 HD (Achernar) |
| Embeddings | Multilingual E5 Small, 384 dimensions, CPU |
| Storage | Embedded local Qdrant |
| Speaker verification | SpeechBrain ECAPA-TDNN on CPU |

Luna uses medium reasoning for voice and text replies, memory extraction and session summaries. Each reply has a 2,048-token ceiling. Extraction and summary requests have a 3,072-token ceiling each. These limits include reasoning tokens. Verbose usage shows reasoning tokens when reported, already included in the output total.

## Local time and calendar context

Nova reads the backend clock in `Europe/Rome` for each spoken or written GPT turn. The instructions include the local date, time, UTC offset, weekday, yesterday, tomorrow and the day after tomorrow. Python handles daylight saving time. Accuracy depends on the system clock. This does not determine the device location or provide live news or weather.

The clock is kept outside the transcript and conversation fingerprint. Each new turn receives a fresh snapshot even when continuing a previous GPT response. The text channel receives no voice name or personal-memory access. Spoken turns include the name only when personalization is active. The context reports permissions already decided by Nova. It cannot grant them.

Run with `--verbose` to see the local date and time sent for each GPT turn.

## Speaker verification

```mermaid
flowchart TD
    Start([Start a conversation]) --> Channel{Channel}
    Channel -->|Text| Chat[Separate chat · memory off]
    Channel -->|Voice| Verify{Verification enabled?}
    Verify -->|No| Owner[Alberto · memory on]
    Verify -->|Yes| Check{Final speaker result}
    Check -->|Guest or tentative| Guest[Continue without memory]
    Check -->|Name only| Name[Personalize without memory]
    Guest -->|Next utterance| Check
    Name -->|Next utterance| Check
    Check -->|Full ECAPA match| Owner
    Owner -->|Further turns| Owner
    Owner -->|Stop| Closed([Clear session state])
    classDef enabled fill:#ffdbc5,stroke:#b9542f,color:#381b16
    classDef limited fill:#eeeaf4,stroke:#806d96,color:#30233d
    class Owner enabled
    class Chat,Guest,Name limited
```

With `--verify-voice`, the microphone stays available even if a phrase is too short to identify the speaker. Nova keeps talking without prompting for another sample. A confirmed match lasts until the conversation ends. **Press Stop before leaving the microphone unattended.**

### Enroll a voice

1. If no profile is enrolled, wait for Nova to finish preparing. Open **Profilo vocale** in the lower right and select **Registra la mia voce** to enroll the owner.
2. Confirm enrollment and read the three displayed phrases using the usual microphone.
3. Start a conversation and speak naturally. Before a full match, short or uncertain turns receive a guest response without a request for more speech.
4. Stop to end the session. Starting again keeps the prepared models loaded.

<details>
<summary>ECAPA thresholds, voice previews and the experimental CAM++ backend</summary>

Enrollment stores a normalized embedding from three samples with at least 2.5 seconds of speech each. A local worker checks the current utterance alongside Chirp. It attempts previews at 0.9, 1.5 and 2.4 seconds of detected speech. A tentative match (Voce compatibile) never unlocks personal memory. After 120 ms of quiet the worker can start the final check. Resumed speech invalidates that decision. After capture, the worker gets a 120 ms budget overlapping STT finalization. An unavailable or inconclusive result falls back to guest access.

With verification enabled, only a final ECAPA match unlocks owner memory. This requires at least 1.8 seconds of speech and cosine similarity of 0.68, or 0.65 from 2.5 seconds onwards. The optional CAM++ backend is limited to tentative matches with a separate profile. See [installation](../INSTALL.md) for the comparison mode.

ECAPA can personalize the conversation by name without unlocking memory. A final score of 0.60 or more starts a 60-second window. A score of 0.45 to below 0.60 can preserve the name within that window without extending it. A lower score, missing evidence, Stop or a new session clears continuity. Only final samples with at least 0.9 seconds of detected speech qualify. These experimental thresholds do not apply to CAM++.

The 60-second window applies only to name personalization before a full match. After a match, short replies retain access to memory and pending confirmations until the conversation ends. Nova does not detect speaker changes during an unlocked conversation.

Speaker matching is a prototype access check. Its thresholds have not been calibrated across genuine and other speakers, and it does not defend against recorded or cloned voices. Enroll only on the owner's trusted Mac.

</details>

## Personal memory

Suppose Nova asks which programming language you prefer and you answer **“Python.”** The previous exchange gives that single word meaning. Nova can propose a preference, check that the answer contains the supporting words and save it after accepting the reply. In a later voice session, a question about choosing an editor can retrieve that preference.

### Reading and writing

```mermaid
flowchart TD
    Turn[Authorized voice turn] --> Read[Local retrieval]
    Turn --> Write{New information?}
    Read --> E5[E5 embedding]
    E5 --> DB[(Local Qdrant)]
    DB --> Rank[Rank and select short excerpts]
    Rank --> Reply[Luna conversation]
    Write -->|Ordinary statement| Jev[Jev screening]
    Write -->|Explicit save or likely answer| Extract[Luna structured extraction]
    Jev -->|Possible fact| Extract
    Jev -->|No| Skip[No write]
    Extract --> Check{Local validation}
    Check -->|Invalid or duplicate| Skip
    Check -->|Conflict or proposed event| Confirm[Ask for confirmation]
    Check -->|New durable fact| Commit[Session checks and commit]
    Confirm -->|Confirmed| Commit
    Commit --> DB
    classDef local fill:#ffdbc5,stroke:#b9542f,color:#381b16
    classDef cloud fill:#e6e9ff,stroke:#6766a4,color:#202349
    class Read,E5,DB,Rank,Check,Commit local
    class Jev,Extract,Reply cloud
```

**Peach** marks local processing and storage. **Blue** marks model API calls. Jev screens potential writes. Retrieval works independently, including when Jev is unavailable.

| Decision | Backend behavior |
|---|---|
| What to retrieve | E5 embeds the question locally. A short follow-up can trigger a second search using the previous user message. Qdrant enforces owner, active state, encoder and expiry. |
| What to send to Luna | Ranking combines similarity, words in common, score gaps and language cues. The reply receives up to two excerpts, or three for weak personal matches, within a 600-byte serialized list. |
| What to save | A single extraction returns up to three facts with type, domain, quoted evidence, optional expiry and a possible conflict. Local code checks the quote against the current utterance and discards it before writing. |
| What to confirm | A detected conflict opens one edit preview. Other facts from that batch remain unsaved. Automatically proposed events and other time-limited facts require confirmation. |
| When a fact expires | A dated fact stays valid through its final day in Europe/Rome. Expired points stay on disk but disappear from searches, counts and new listings. Records without an expiry remain available. |

Current excerpts stay outside the transcript fingerprint and session notes. The extractor may separately receive up to three nearby facts, limited to 600 characters combined, to spot duplicates and conflicts.

The session thread serializes writes. It waits up to five additional seconds for optional analysis, then discards late results. While a timed-out request is still running, Nova skips further automatic analyses. Stop invalidates pending work.

### Review, edit and delete

Ask Nova to list your memories, then refer to an item by number or topic. Lists contain five items per page. A topic search offers up to four candidates. **Check the quoted fact before confirming.**

| Intent | Example spoken phrase |
|---|---|
| List and continue | “Estrai tutti i ricordi” then “Continua con gli altri ricordi” |
| Select a listed item | “Modifica il ricordo numero 3” |
| Correct an age | “Vorrei modificare il ricordo riguardante la mia età” then “Ho 35 anni” |
| Resume after an uncertain voice | “Riprendi la gestione dei miei ricordi personali” |
| Find a memory to update | “Modifica il ricordo sul caffè” |
| Supply the replacement | “Il nuovo ricordo è che preferisco il tè verde” |
| Confirm the displayed change | “Confermo la modifica di questo ricordo” |
| Find a memory to remove | “Elimina il ricordo sul caffè” |
| Confirm removal | “Confermo la cancellazione di questo ricordo” |
| Review another result | “Mostrami il ricordo successivo” |
| Cancel | “Annulla” |

A generic **“Sì”** leaves an edit or deletion pending. The specific confirmation must arrive within two minutes. **“Annulla”** or Stop discards the draft. If verification interrupted the initial request, resume it after a full match.

<details>
<summary>How Nova verifies a change</summary>

An age-specific deletion matches the requested number in digits or Italian words. If that age is absent, Nova does not substitute another. Simple age corrections are parsed locally. Free-form edits use one structured Luna extraction with the selected fact.

Before applying an edit or deletion, Nova rechecks ownership, the record ID and its revision. An edit replaces the vector and metadata at the same ID. A deletion removes one point. Nova verifies the database result, then clears the local conversation and GPT continuation after success. There is no bulk deletion or undo.

</details>
