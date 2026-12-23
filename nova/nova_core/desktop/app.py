"""Desktop window, worker lifecycle and command-line entry point."""
import argparse
import logging
import threading
from pathlib import Path

from nova_core.desktop.config import Config
from nova_core.conversation.context import TurnContext
from nova_core.console import event
from nova_core.conversation.gpt_backend import LunaBackend, MODEL
from nova_core.conversation.llm import chat_prompt
from nova_core.desktop.pipeline import Cancelled, Closed, Pipeline, TurnNotice

VERSION = "3.0"


def parse_options(argv=None):
    parser = argparse.ArgumentParser(description="Nova: assistente vocale con GPT e Jev.")
    parser.add_argument('mode', nargs='?', choices=('online',))
    parser.add_argument('--verbose', action='store_true', help='Mostra tempi, diagnostica e warning nel terminale.')
    parser.add_argument('--verify-voice', action='store_true',
                        help='Richiedi il riconoscimento di Alberto per attivare la memoria in ogni conversazione vocale.')
    parser.add_argument('--chirp', action='store_true', help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def parse_config(argv=None):
    return Config(verify_voice=parse_options(argv).verify_voice)


class NovaApp:
    """Applicazione desktop: finestra, stato dell'interfaccia e worker vocale.

    Crea e riutilizza una Pipeline nel worker, che esegue un turno alla volta.
    Espone i comandi della finestra (avvio, stop, registrazione della voce),
    pubblica messaggi e stato e coordina apertura e chiusura degli stream audio.
    I componenti vocali e la cronologia sono invece custoditi dalla Pipeline.
    """

    def __init__(self, factory=Pipeline, config=None):
        self.config = config or Config()
        self._enrollment_pending = False
        self._initialize_pending = False
        self._factory = (lambda: Pipeline(self.config)) if factory is Pipeline else factory
        self._lock = threading.RLock()
        self._audio_lock = threading.RLock()
        self._wake = threading.Event()
        self._cancel = threading.Event()
        self._output_stream = None
        self._input_stream = None
        self._audio_close_thread = None
        self._closed = False
        self._started = False
        self._pending = False
        self._pipeline = None
        self._chat = None
        self._prepared = False
        self._window = None
        self._layout_lock = threading.Lock()
        self._playback = None
        self._input_level = 0.0
        self._full_size = None
        self._window_maximized = False
        self._data = {
            "state": "loading",
            "hint": self.config.text("Caricamento dei componenti vocali…", "Loading voice components…"),
            "prepared": False,
            "busy": True,
            "conversation": False,
            "session": 0,
            "channel": "voice",
            "failed_text": "",
            "identity": None,
            "verify_voice": self.config.verify_voice,
            "voice_preview": False,
            "enrolled": False,
            "memory_status": "",
            "messages": [],
            "revision": 0,
            "language": self.config.language,
            "voice": "Achernar",
            "version": VERSION,
            "silence_seconds": self.config.silence_seconds,
        }

    def ready(self):
        with self._lock:
            if not self._started and not self._closed:
                self._started = True
                self._thread = threading.Thread(target=self._worker, name="nova-pipeline", daemon=True)
                self._thread.start()
        return self.snapshot()

    def retry_preparation(self):
        with self._lock:
            if self._closed or self._prepared or self._data['busy']:
                return {'accepted': False}
            self._cancel.clear()
            self._data['busy'] = True
            self._publish('loading', 'Preparazione di Nova…')
            self._initialize_pending = True
            self._wake.set()
            return {'accepted': True}

    def enroll_voice(self):
        if not self.config.verify_voice:
            return {"accepted": False}
        with self._lock:
            if self._closed or not self._prepared or self._data['busy'] or self._data['conversation']:
                return {'accepted': False}
            self._cancel.clear()
            self._enrollment_pending = True
            if self._data['channel'] == 'text':
                self._reset_dialog('voice')
            self._data.update(busy=True, conversation=True, identity=None)
            self._publish('listen', 'Registrazione della voce: prepara tre frasi.')
            self._wake.set()
            return {'accepted': True}

    def _set_playback(self, playback):
        with self._lock:
            self._playback = playback

    def snapshot(self, since_revision=None, with_progress=False):
        with self._lock:
            unchanged = since_revision == self._data["revision"]
            state = self._data['state']
            progress = {}
            if with_progress and not self._cancel.is_set() and not self._closed:
                if state == 'speak' and self._playback is not None:
                    progress['speech'] = self._playback.caption_snapshot()
                if state == 'listen':
                    progress['input_level'] = self._input_level
            if unchanged:
                # Do not resend the whole conversation at playback refresh rate.
                return dict(revision=since_revision, progress_only=True, **progress) if progress else None
            return {**self._data, **progress, "messages": [dict(m) for m in self._data["messages"]]}

    def compact(self, enabled):
        """Keep the original native frame, including the macOS title bar."""
        with self._layout_lock:
            window = self._window
            if self._closed or window is None or self._window_maximized:
                return False
            if enabled:
                if window.height > 128:
                    self._full_size = (window.width, window.height)
                window.resize(420, 128)
            else:
                width, height = self._full_size or (460, 700)
                window.resize(width, height)
                self._full_size = None
            return True

    def _reset_dialog(self, channel):
        # Never pass a GPT continuation, identity or memory across channels.
        self._chat = None
        self._data.update(channel=channel, identity=None, voice_preview=False, messages=[], memory_status="",
                          failed_text="", session=self._data["session"] + 1)

    def send_text(self, text):
        """Queue one written turn on the same worker, bypassing all audio stages."""
        if not isinstance(text, str) or not text.strip():
            return {"accepted": False}
        with self._lock:
            if self._closed or not self._started or self._data["busy"] or self._data["conversation"]:
                return {"accepted": False}
            self._cancel.clear()
            if self._data['channel'] != 'text':
                self._reset_dialog('text')
            self._data.update(busy=True, failed_text="")
            self._message("user", text.strip())
            self._pending = True
            self._publish("think", self.config.text("Sto scrivendo…", "Writing…"))
            self._wake.set()
            return {"accepted": True}

    def cancel_text(self):
        with self._lock:
            if (self._closed or self._data["channel"] != "text" or
                    not self._data["busy"] or self._data["state"] != "think"):
                return {"accepted": False}
            self._cancel.set()
            self._publish('stopping', self.config.text("Interrompo…", "Stopping…"))
            return {"accepted": True}

    def clear_chat(self):
        with self._lock:
            if self._closed or self._data["channel"] != "text" or self._data["busy"]:
                return {"accepted": False}
            self._reset_dialog('text')
            self._publish("idle", "")
            return {"accepted": True}

    def _execute_text(self):
        # The last user bubble is provisional until the response is accepted.
        with self._lock:
            history = [{"role": "system", "content": chat_prompt(self.config.language)}]
            history.extend({"role": m["role"], "content": m["text"]} for m in self._data["messages"])
        try:
            self._check_open()
            if self._chat is None:
                self._chat = LunaBackend()
            response = self._chat.chat(
                model=MODEL, messages=history, check_open=self._check_open,
                turn_context=TurnContext(self.config.language, "text"))
            reply = response.message.content
            if not isinstance(reply, str) or not reply.strip() or getattr(response, 'done_reason', None) == 'length':
                raise ValueError('Incomplete text response')
            with self._lock:
                self._check_open()
                self._chat.commit_response(response)
                self._message("assistant", reply)
                self._data["busy"] = False
                self._publish("idle", "")
        except Closed:
            return
        except Exception as exc:
            with self._lock:
                if self._closed:
                    return
                self._data["failed_text"] = self._data["messages"].pop()["text"]
                self._data["busy"] = False
                if self._cancel.is_set():
                    self._publish("idle", "")
                else:
                    logging.warning("Nova: errore chat [%s]", type(exc).__name__)
                    self._publish("error", self.config.text(
                        "Risposta non disponibile. Riprova.", "No reply available. Try again."))

    def start_turn(self):
        with self._lock:
            if self._closed or not self._started or not self._prepared or self._data["busy"]:
                return {"accepted": False}
            self._cancel.clear()
            self._reset_dialog("voice")
            self._data.update(busy=True, conversation=True)
            self._pending = True
            self._publish("think", self.config.text("Preparazione del turno…", "Preparing…"))
            self._wake.set()
            return {"accepted": True}

    def stop_conversation(self):
        with self._lock:
            if self._closed or not self._data["conversation"]:
                return {"accepted": False}
            self._cancel.set()
            self._data["conversation"] = False
            self._data['identity'] = None
            self._data['memory_status'] = ''
            self._data['messages'] = []
            self._data['session'] += 1
            self._publish("stopping", self.config.text("Arresto della conversazione…", "Stopping conversation…"))
        self._stop_audio()
        return {"accepted": True}

    def _stop_audio(self, close=False):
        voice = getattr(self._pipeline, 'voce', None)
        if hasattr(voice, 'cancel'):
            try:
                voice.cancel()
            except Exception:
                logging.exception("Nova: speech stream cancellation failed")
        # Serialize native operations, never while holding the state/GUI lock.
        with self._audio_lock:
            with self._lock:
                streams = (self._output_stream, self._input_stream)
            for stream in streams:
                if stream is not None:
                    try:
                        stream.abort()
                    except Exception:
                        logging.exception("Nova: audio stream stop failed")
                    if close:
                        try:
                            stream.close()
                        except Exception:
                            logging.exception("Nova: audio stream close failed")
                        finally:
                            with self._lock:
                                if self._output_stream is stream:
                                    self._output_stream = None
                                if self._input_stream is stream:
                                    self._input_stream = None

    def _start_output(self, stream):
        with self._audio_lock:
            with self._lock:
                self._check_open()
                self._output_stream = stream
            stream.start()
            self._check_open()

    def _release_output(self, stream, drain=False):
        with self._audio_lock:
            self._close_output(stream, drain)

    def _close_output(self, stream, drain):
        # Do not hold the app lock while PortAudio joins its callback thread.
        try:
            if getattr(stream, "closed", False) is True:
                return
            # Successful playback must drain device buffers before close.
            # Cancellation and failures retain immediate abort semantics.
            if drain and not self._cancel.is_set() and not self._closed:
                stream.stop()
            else:
                stream.abort()
        finally:
            try:
                if getattr(stream, "closed", False) is not True:
                    stream.close()
            finally:
                with self._lock:
                    if self._output_stream is stream:
                        self._output_stream = None

    def _start_input(self, stream):
        with self._audio_lock:
            with self._lock:
                self._check_open()
                self._input_stream = stream
            stream.start()
            self._check_open()

    def _release_input(self, stream):
        with self._audio_lock:
            try:
                if getattr(stream, "closed", False) is not True:
                    stream.close()
            finally:
                with self._lock:
                    if self._input_stream is stream:
                        self._input_stream = None

    def _on_window_maximized(self):
        self._window_maximized = True

    def _on_window_restored(self):
        self._window_maximized = False

    def _publish(self, state, hint):
        with self._lock:
            if not self._closed and (not self._cancel.is_set() or state in ("stopping", "idle", "error")):
                self._data.update(state=state, hint=hint, revision=self._data["revision"] + 1)

    def _message(self, role, text):
        with self._lock:
            self._check_open()
            self._data["messages"].append({"role": role, "text": text})
            self._data["revision"] += 1

    def _check_open(self):
        with self._lock:
            if self._closed:
                raise Closed()
            if self._cancel.is_set():
                raise Cancelled()

    def _close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._pending = False
            self._cancel.set()
            self._data["conversation"] = False
            self._wake.set()
        # Cocoa calls this synchronously on its main thread. Native audio may
        # block, so let the window close while cleanup runs off the UI thread.
        self._audio_close_thread = threading.Thread(target=self._stop_audio, kwargs={"close": True},
                                                    name="nova-audio-close", daemon=True)
        self._audio_close_thread.start()

    def _worker(self):
        self._execute(initialize_only=True)
        while True:
            self._wake.wait()
            self._wake.clear()
            with self._lock:
                if self._closed:
                    if self._pipeline is not None and hasattr(self._pipeline, 'close'):
                        self._pipeline.close()
                        self._pipeline = None
                    return
                initialize = self._initialize_pending
                enrollment = self._enrollment_pending
                if not (self._pending or initialize or enrollment):
                    continue
                written = self._pending and self._data["channel"] == "text"
                self._pending = False
                self._initialize_pending = False
                self._enrollment_pending = False
            if written:
                self._execute_text()
            else:
                self._execute(initialize_only=initialize, enrollment=enrollment)

    def _execute(self, initialize_only=False, enrollment=False):
        try:
            if self._pipeline is None:
                self._publish("loading", self.config.text("Caricamento dei componenti vocali…", "Loading voice components…"))
                from nova_core.console import model_output
                with model_output():
                    pipeline = self._factory()
                with self._lock:
                    if self._closed or self._cancel.is_set():
                        if hasattr(pipeline, 'close'):
                            pipeline.close()
                        self._check_open()
                    self._pipeline = pipeline
            self._check_open()
            if not self._prepared:
                warmup = getattr(self._pipeline, "warmup", None)
                if warmup is not None:
                    from nova_core.console import model_output
                    with model_output():
                        warmup(self)
                self._check_open()
                self._prepared = True
                self._data['prepared'] = True
                self._data['enrolled'] = bool(getattr(getattr(self._pipeline, 'speaker', None), 'enrolled', False))
                event('Nova pronta.')
            if enrollment:
                self._pipeline.enroll_voice(self)
                self._data['enrolled'] = self._pipeline.speaker.enrolled
            elif initialize_only:
                self._publish("idle", self.config.text("Premi il microfono per avviare la conversazione.", "Press the microphone to start a conversation."))
            else:
                begin = getattr(self._pipeline, 'begin_session', None)
                if begin is not None:
                    begin()
                while True:
                    self._check_open()
                    result = self._pipeline.turno(self)
                    self._check_open()
                    if isinstance(result, TurnNotice):
                        with self._lock:
                            self._check_open()
                            self._data["conversation"] = False
                            self._publish("idle", result.hint + " " + self.config.text(
                                "Premi il microfono per riprovare.", "Press the microphone to retry."))
                        break
                    # Let the final speaker tail decay before reopening the microphone.
                    if self._cancel.wait(.25):
                        self._check_open()
        except Cancelled:
            self._publish("idle", self.config.text("Conversazione fermata. Premi il microfono per ricominciare.", "Conversation stopped. Press the microphone to start again."))
        except Closed:
            return
        except Exception as exc:
            logging.exception("Nova: errore nella pipeline")
            self._stop_audio()
            if not self._prepared and self._factory is not None:
                if self._pipeline is not None and hasattr(self._pipeline, 'close'):
                    self._pipeline.close()
                self._pipeline = None
                self._data['prepared'] = False
            self._publish("error", f"{type(exc).__name__}: {exc}. " + (self.config.text("Premi il microfono per riprovare.", "Press the microphone to retry.") if self._prepared else "Correggi il problema e premi Riprova."))
        finally:
            if self._pipeline is not None and not initialize_only:
                end = getattr(self._pipeline, 'end_session', None)
                if end is not None:
                    end()
            if self._closed and self._pipeline is not None and hasattr(self._pipeline, 'close'):
                self._pipeline.close()
                self._pipeline = None
            with self._lock:
                self._data['identity'] = None
                self._data["busy"] = self._closed
                self._data["conversation"] = False
                self._data["revision"] += 1


def main(argv=None):
    from nova_core.console import configure_console
    options = parse_options(argv)
    configure_console(options.verbose)
    import webview
    app = NovaApp(config=Config(verify_voice=options.verify_voice))
    # Inline local HTML: no server exposing the source directory.
    ui = Path(__file__).with_name("ui")
    html = (ui / "nova-window.html").read_text(encoding="utf-8")
    window = webview.create_window("Nova", html=html, js_api=app, width=460, height=700, min_size=(320, 128), background_color="#100f15", text_select=True)
    app._window = window
    window.events.closing += app._close
    window.events.maximized += app._on_window_maximized
    window.events.restored += app._on_window_restored
    try:
        webview.start(icon=str(ui / "nova-icon.png"))
    finally:
        app._close()
        if app._audio_close_thread is not None:
            # The Cocoa event loop has already returned; do not wait in its
            # closing callback. Give native device cleanup a bounded head start.
            app._audio_close_thread.join(timeout=1)
