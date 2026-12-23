"""Google Cloud Chirp 3 HD speech and a standalone latency probe."""
from itertools import chain
from time import perf_counter
import wave

import numpy as np

from nova_core.paths import ROOT_DIR

LANGUAGE = "it-IT"
SAMPLE_RATE = 24_000
# This deadline covers the entire RPC, including backpressure from playback.
STREAM_TIMEOUT_SECONDS = 60


class SpeechDeadline(Exception):
    """The TTS transport expired, possibly after delivering some audio."""


class ChirpVoice:
    def __init__(self, language_code=LANGUAGE):
        try:
            from google.cloud import texttospeech
        except ModuleNotFoundError as exc:
            raise RuntimeError("Installa google-cloud-texttospeech nell'ambiente di Nova.") from exc

        from google.auth.exceptions import DefaultCredentialsError

        self._active = None
        self.language_code = language_code
        self.tts = texttospeech
        try:
            self.client = texttospeech.TextToSpeechClient()
        except DefaultCredentialsError as exc:
            raise RuntimeError(
                "Configura Google ADC con gcloud auth application-default login "
                "oppure indica il file di credenziali in GOOGLE_APPLICATION_CREDENTIALS."
            ) from exc

    def cancel(self):
        active = self._active
        if active is not None:
            active.cancel()

    def stream(self, sentences, *, voice="Achernar"):
        from google.api_core.exceptions import DeadlineExceeded

        tts = self.tts
        config = tts.StreamingSynthesizeConfig(
            voice=tts.VoiceSelectionParams(name=f"{self.language_code}-Chirp3-HD-{voice}", language_code=self.language_code),
            streaming_audio_config=tts.StreamingAudioConfig(
                audio_encoding=tts.AudioEncoding.PCM, sample_rate_hertz=SAMPLE_RATE
            ),
        )
        texts = (
            tts.StreamingSynthesizeRequest(input=tts.StreamingSynthesisInput(text=sentence))
            for sentence in sentences
        )
        requests = chain([tts.StreamingSynthesizeRequest(streaming_config=config)], texts)
        responses = None
        start = perf_counter()
        pending = b""
        try:
            responses = self.client.streaming_synthesize(requests, timeout=STREAM_TIMEOUT_SECONDS)
            self._active = responses
            for response in responses:
                data = pending + response.audio_content
                end = len(data) - len(data) % 2
                pending = data[end:]
                if end:
                    yield np.frombuffer(data[:end], dtype="<i2")
            if pending:
                raise RuntimeError("Campione PCM incompleto.")
        except DeadlineExceeded as exc:
            raise SpeechDeadline(f'Chirp 504 dopo {perf_counter() - start:.2f} s '
                                 f'(limite locale {STREAM_TIMEOUT_SECONDS} s)') from exc
        finally:
            self._active = None
            if responses is not None:
                responses.cancel()


def main():
    phrases = [
        "Ciao, sono Nova.",
        "Alle diciotto e trenta Cerberus ha rilevato un movimento sul Raspberry Pi.",
        "Vuoi che ti riepiloghi l'ultimo evento registrato?",
    ]
    voice = ChirpVoice()
    for attempt in range(1, 4):
        start = perf_counter()
        first_audio = None
        chunks = []
        for chunk in voice.stream(phrases):
            if first_audio is None:
                first_audio = perf_counter() - start
            chunks.append(chunk)
        elapsed = perf_counter() - start
        if not chunks:
            raise RuntimeError("Chirp non ha restituito audio.")
        audio = np.concatenate(chunks)
        duration = len(audio) / SAMPLE_RATE
        print(f"Prova {attempt}: primo audio {first_audio:.3f} s, "
              f"totale {elapsed:.3f} s per {duration:.2f} s di audio "
              f"(tempo / durata: {elapsed / duration:.2f}).")

    directory = ROOT_DIR / ".private" / "audio"
    directory.mkdir(parents=True, exist_ok=True)
    with wave.open(str(directory / "chirp-achernar.wav"), "wb") as output:
        output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        output.writeframes(audio.tobytes())


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
