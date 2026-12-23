# Nova installation

For Nova desktop on Apple Silicon, use Python 3.12. For iPhone, follow the [mobile service guide](nova_service/README.md).

## Environment

With the existing environment:

```sh
uv pip install --python .venv/bin/python -r requirements.txt
```

For a new environment, create it first with `uv venv --python 3.12 .venv`. The requirements are a development-environment snapshot, not a cross-platform lock file. A clean-machine installation has not been validated.


The first launch may download E5 model weights. ECAPA loads only with `--verify-voice`.

## Online credentials

Keep the existing `config.toml` and add a `JEV_API_KEY` entry. Alternatively copy `config.example.toml` to `config.toml` only when no configuration exists, then fill both keys:

```toml
API_KEY = "your OpenAI key"
JEV_API_KEY = "your TypeSafe key"
```

`TYPESAFE_API_KEY` can supply the TypeSafe key instead. Nova checks the OpenAI key at startup. The TypeSafe key is checked on demand for automatic write screening. Local retrieval and conversation remain available if Jev fails. Configure both services for all features.

For the default Achernar voice, enable Cloud Text-to-Speech and Cloud Speech-to-Text on a Google Cloud project with billing. Set up [Application Default Credentials](https://docs.cloud.google.com/text-to-speech/docs/authentication) with `gcloud auth application-default login` or point `GOOGLE_APPLICATION_CREDENTIALS` to an existing credential file.

If the login leaves the quota project unset, run `gcloud auth application-default set-quota-project PROJECT_ID` with the project where both Cloud Text-to-Speech and Cloud Speech-to-Text are enabled.

## Launch

```sh
.venv/bin/python nova.py
.venv/bin/python nova.py online
```

Nova prepares automatically. After an initialization error, correct the problem and select **Riprova preparazione**.

Nova starts with the Italian Achernar voice, a 0.6-second silence threshold and a 60-second utterance cap. Audio device IDs remain `MICROFONO` and `USCITA` in `nova_core/desktop/pipeline.py`; inspect devices using `.venv/bin/python -m sounddevice` and grant macOS microphone permission when needed.

## Terminal output

Normal startup keeps concise API-call events (GPT and Jev), mode readiness, successful memory writes and errors. Timings, classification/voice diagnostics, ordinary warnings, stack traces and third-party initialization prints are hidden. Error and memory status remain visible in the window.

```sh
.venv/bin/python nova.py --verbose
.venv/bin/python nova.py online --verbose
```

The macOS launcher preserves the verbose flag.

## Send a written message

Select **Scrivi a Nova** in the lower left. Use Enter to send and Shift+Enter for a new line. Written replies use the configured OpenAI key. This mode does not request microphone access or use speech synthesis, speaker verification or personal memory.

## Optional voice verification

Default voice mode uses Alberto’s profile immediately. Anyone speaking to Nova can access and change personal memories. For verification at the start of each conversation, run `.venv/bin/python nova.py --verify-voice --verbose`. Existing ECAPA profiles work without re-enrollment.

After preparation, open **Profilo vocale** in the lower right, click **Registra la mia voce**, confirm, and read each of the three displayed phrases naturally with the microphone normally used for Nova. No enrollment recording occurs on startup. Enrollment writes an embedding, not the raw recordings. Enrollment cannot establish the person's legal identity: use it only on the owner's trusted Mac.

Nova checks each spoken turn until the first full match. Missing, short, uncertain or late results allow conversation with personal memory disabled. No additional phrase is requested. The ECAPA label **Alberto · dialogo** means name-only personalization. Changes between guest, name-only and owner access clear prior conversation context. With `--verbose`, read the **Voce finale** line for the actual turn decision. An ECAPA match with at least 1.8 seconds of detected speech unlocks memory until the conversation ends. Subsequent speakers share that access. Press Stop to lock it again. This prototype is vulnerable to replay and voice cloning.

### Optional CAM++ comparison

From the Nova directory, install the optional dependencies and download the [3D-Speaker model](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) once.

```sh
uv pip install --python .venv/bin/python sherpa-onnx==2.0.4 sherpa-onnx-core==2.0.4
mkdir -p .models
curl -fL -o .models/campplus.onnx https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx
shasum -a 256 .models/campplus.onnx
```

The tested file has SHA-256 `98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5`. Launch with `NOVA_SPEAKER=campplus .venv/bin/python nova.py --verify-voice --verbose`. Enroll a new profile for this model under `.private/speaker/campplus/`. ECAPA requires every pair to reach 0.65. CAM++ requires at least one pair at 0.60, no pair below 0.55 and each sample at 0.60 or higher against the normalized mean of the other two. If one pair qualifies, Nova can keep the closest pair and retry the remaining phrase once. Verbose mode reports all three scores. CAM++ matches are indicative only and leave personal memory off. To use the original ECAPA profile again, pass `--verify-voice` without the environment variable.

## Private storage

`.private/speaker/` contains the speaker profile and its model assets. `.private/memory/` contains the live Qdrant archive; the retired vector-memory laboratory has been removed. Both are excluded from Git. Legacy recordings can be kept in `.private/audio/`. Microphone turns do not write audio there.

Back up `.private/` with Nova closed. No encryption-at-rest feature is implemented by Nova; protect the Mac account and disk. These private files are not distributed in the repository.

## Measure Chirp 3 HD latency

```sh
.venv/bin/python -m nova_core.speech.chirp
.venv/bin/python nova.py --verbose
```

The standalone probe streams three Italian sentences with Achernar three times, prints time to first audio and synthesis time relative to audio duration, and saves the last take as `.private/audio/chirp-achernar.wav`. With verbose logging, Nova reports time to the first audio block, time to playback start, elapsed time since microphone capture ended, and audio interruptions. The capture-to-playback timing starts after voice activity detection has closed the capture.

Speech recognition uses `chirp_3` on `eu-speech.googleapis.com`. Nova uses `GOOGLE_CLOUD_PROJECT`, the ADC project, or the ADC quota project as the recognizer project. Set `GOOGLE_CLOUD_PROJECT` explicitly when Speech-to-Text belongs to a different project. Verbose mode reports `Chirp STT, attesa dopo cattura`, the delay between the end of microphone capture and the completed transcript. Audio is sent during capture.
