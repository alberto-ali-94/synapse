"""Transcribe mono PCM16 audio with Google Cloud Speech-to-Text V2."""
import os
import queue
import threading
from time import monotonic

import google.auth
from google.api_core.client_options import ClientOptions
from google.cloud.speech_v2 import SpeechClient
from google.cloud.speech_v2.types import cloud_speech

SAMPLE_RATE = 16_000
LOCATION = "eu"
CHUNK_BYTES = 4096


class ChirpTranscriber:
    def __init__(self):
        credentials, detected_project = google.auth.default()
        project = (
            os.environ.get("GOOGLE_CLOUD_PROJECT")
            or detected_project
            or credentials.quota_project_id
        )
        if not project:
            raise RuntimeError("Imposta GOOGLE_CLOUD_PROJECT con l'ID del progetto Speech-to-Text.")
        self.recognizer = f"projects/{project}/locations/{LOCATION}/recognizers/_"
        self.client = SpeechClient(
            credentials=credentials,
            client_options=ClientOptions(api_endpoint=f"{LOCATION}-speech.googleapis.com"),
        )

    def session(self, *, language, check_open):
        return RecognitionSession(self, language, check_open)

    def transcribe(self, chunks, *, language, check_open=lambda: None, on_call=lambda call: None):
        config = cloud_speech.RecognitionConfig(
            explicit_decoding_config=cloud_speech.ExplicitDecodingConfig(
                encoding=cloud_speech.ExplicitDecodingConfig.AudioEncoding.LINEAR16,
                sample_rate_hertz=SAMPLE_RATE,
                audio_channel_count=1,
            ),
            language_codes=["it-IT" if language == "it" else "en-US"],
            model="chirp_3",
        )
        def requests():
            yield cloud_speech.StreamingRecognizeRequest(
                recognizer=self.recognizer,
                streaming_config=cloud_speech.StreamingRecognitionConfig(config=config),
            )
            for chunk in chunks:
                check_open()
                for start in range(0, len(chunk), CHUNK_BYTES):
                    yield cloud_speech.StreamingRecognizeRequest(audio=chunk[start:start + CHUNK_BYTES])

        responses = self.client.streaming_recognize(requests=requests(), timeout=320)
        on_call(responses)
        parts = []
        try:
            for response in responses:
                check_open()
                parts.extend(
                    result.alternatives[0].transcript
                    for result in response.results
                    if result.is_final and result.alternatives
                )
        finally:
            responses.cancel()
        check_open()
        return " ".join(parts).strip()


class RecognitionSession:
    """Feed microphone audio while a worker receives recognition results."""
    def __init__(self, transcriber, language, check_open):
        self.transcriber = transcriber
        self.language = language
        self.check_open = check_open
        self.audio = queue.Queue(maxsize=100)
        self.stopped = threading.Event()
        self.done = threading.Event()
        self.thread = None
        self.text = ""
        self.error = None
        self.call = None

    def __enter__(self):
        return self

    def _chunks(self):
        while not self.stopped.is_set():
            try:
                chunk = self.audio.get(timeout=.1)
            except queue.Empty:
                continue
            if chunk is None:
                return
            yield chunk

    def _set_call(self, call):
        self.call = call
        if self.stopped.is_set():
            call.cancel()

    def _run(self):
        try:
            self.text = self.transcriber.transcribe(
                self._chunks(), language=self.language, check_open=self.check_open, on_call=self._set_call
            )
        except Exception as exc:
            self.error = exc
        finally:
            self.done.set()

    def send(self, chunk):
        self.check_open()
        if self.error is not None:
            raise self.error
        if self.done.is_set():
            raise RuntimeError("Chirp STT ha chiuso lo stream durante la cattura.")
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="nova-stt", daemon=True)
            self.thread.start()
        try:
            self.audio.put_nowait(chunk)
        except queue.Full:
            raise RuntimeError("Invio audio a Chirp troppo lento: riprova.") from None

    def finish(self):
        if self.thread is None:
            return ""
        deadline = monotonic() + 20
        while not self.done.is_set():
            self.check_open()
            if monotonic() > deadline:
                raise TimeoutError("Chirp STT non ha terminato la trascrizione.")
            try:
                self.audio.put(None, timeout=.1)
                break
            except queue.Full:
                continue
        while not self.done.wait(.1):
            self.check_open()
            if monotonic() > deadline:
                raise TimeoutError("Chirp STT non ha terminato la trascrizione.")
        self.check_open()
        if self.error is not None:
            raise self.error
        return self.text

    def __exit__(self, *exc):
        self.stopped.set()
        if self.call is not None:
            self.call.cancel()
        if self.thread is not None:
            self.thread.join(timeout=1)
