"""Record, transcribe and answer one spoken turn at a time."""
from dataclasses import dataclass
import logging
import warnings
from time import perf_counter, monotonic

from nova_core.desktop.config import Config
from nova_core.memory import memory_changes as changes
from nova_core.conversation.context import TurnContext
from nova_core.console import diagnostic
from nova_core.conversation.gpt_backend import (LunaBackend, MODEL, REASONING_EFFORT, STRUCTURED_TOKEN_LIMIT,
                                   load_key, parse_response)
from nova_core.paths import ROOT_DIR
from nova_core.speech.speech_text import normalize_speech_numbers
from nova_core.speech.chirp import ChirpVoice, SpeechDeadline
from nova_core.speech.transcription import ChirpTranscriber

MICROFONO = 0
USCITA = 1


def validate_backend_config():
    load_key()


@dataclass(frozen=True)
class TurnNotice:
    """End continuous listening and keep an actionable notice visible."""
    hint: str


class Pipeline:
    """Componenti vocali e dati della conversazione, usati dal worker di NovaApp.

    Riunisce trascrittore, verifica vocale, memoria personale, modello GPT e
    sintesi vocale. Conserva identità e cronologia della sessione corrente.
    NovaApp la crea al primo avvio; begin_session() azzera i dati di sessione.
    Il flusso che usa questi componenti si trova in nova.run_turn().
    """

    def __init__(self, config=None):
        self.config = config or Config()
        validate_backend_config()
        self.llm = LunaBackend()
        import os
        os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        warnings.filterwarnings("ignore", message=r"dropout option adds dropout after all but last recurrent layer.*", category=UserWarning, module=r"torch\.nn\.modules\.rnn$")
        warnings.filterwarnings("ignore", message=r".*torch\.nn\.utils\.weight_norm.*deprecated.*", category=FutureWarning, module=r"torch\.nn\.utils\.weight_norm$")
        class FiltroRedirectMac(logging.Filter):
            def filter(self, record):
                return record.getMessage() != "NOTE: Redirects are currently not supported in MacOs."
        logging.getLogger("torch.distributed.elastic.multiprocessing.redirects").addFilter(FiltroRedirectMac())
        import sounddevice
        import emoji
        self.sd = sounddevice
        self.emoji = emoji
        self.transcriber = ChirpTranscriber()
        self.voce = ChirpVoice("it-IT" if self.config.language == "it" else "en-US")
        self.messaggi = [{"role": "system", "content": self.config.prompt}]
        self.identity = None
        self._personal_until = 0.0
        self._paused_request = None
        self._memory_context = ''
        self._memory_turn = None
        self._init_personal_memory()

    def _init_personal_memory(self):
        import os
        private = ROOT_DIR / '.private'
        private.mkdir(mode=0o700, exist_ok=True)
        os.chmod(private, 0o700)
        from nova_core.memory.memory_classifier import JevClassifier
        from nova_core.memory.persistent_memory import MemoryStore, PersonalMemory
        self.speaker = None
        if self.config.verify_voice:
            from nova_core.identity.speaker import create_verifier
            self.speaker = create_verifier(private / 'speaker')
        classifier = JevClassifier(ROOT_DIR / 'config.toml')
        self.memory = PersonalMemory(MemoryStore(ROOT_DIR / '.private' / 'memory'), classifier, self._extract_memories, background=True)

    def begin_session(self):
        self.identity = None
        self._personal_until = 0.0
        self._paused_request = None
        self._memory_context = ''
        self._memory_turn = None
        self.memory.reset()
        self.messaggi = [{'role': 'system', 'content': self.config.prompt}]
        self.llm = LunaBackend()

    def end_session(self):
        self.begin_session()

    def close(self):
        if getattr(self, '_voice_worker', None) is not None:
            self._voice_worker.close()
            self._voice_worker = None
        if getattr(self, 'memory', None) is not None:
            self.memory.close()

    def _extract_memories(self, prompt, text, check):
        check()
        from nova_core.memory.persistent_memory import EXTRACTION_FORMAT
        payload = {
            'model': MODEL, 'instructions': prompt, 'input': [{'role': 'user', 'content': text}],
            'reasoning': {'effort': REASONING_EFFORT}, 'max_output_tokens': STRUCTURED_TOKEN_LIMIT, 'store': False,
            'text': {'format': EXTRACTION_FORMAT},
        }
        result = parse_response(self.llm._request(payload, load_key(self.llm.config_path), check, 'estrazione ricordi'),
                                phase='estrazione ricordi')
        check()
        if getattr(result, 'done_reason', None) == 'length':
            raise ValueError('Estrazione ricordi troncata; nessun salvataggio.')
        return result.message.content

    @staticmethod
    def _set_memory_status(app, status):
        with app._lock:
            app._data['memory_status'] = status
            app._data['revision'] += 1

    def _session_prompt(self):
        identity = getattr(self, 'identity', None)
        prompt = self.config.prompt
        if identity == 'alberto' and self.config.verify_voice:
            prompt += '\nVoce di Alberto verificata in questa sessione. '
            prompt += ('Puoi chiamare l’interlocutore Alberto e rispondere '
                       'alle domande sul suo nome usando questo dato di sessione, senza cercare ricordi.')
        elif identity == 'personal':
            prompt += ("\nPuoi chiamare l'interlocutore Alberto per personalizzare il dialogo. "
                       "La voce è compatibile, ma l'identità non è confermata. "
                       "Memoria personale disattivata. Non dichiarare di aver letto o salvato ricordi.")
        elif identity in ('guest', 'likely') and hasattr(self, 'speaker'):
            prompt += ('\nSessione ospite: identita non verificata. Non attribuire un nome '
                       'all\'interlocutore sulla base di sessioni precedenti. Memoria personale disabilitata.')
        return prompt

    def _accept_program_reply(self, app, text, reply):
        with app._lock:
            app._check_open()
            self.messaggi[0] = {'role': 'system', 'content': self._session_prompt()}
            self.messaggi += [{'role': 'user', 'content': text}, {'role': 'assistant', 'content': reply}]
            app._message('assistant', reply)
        return reply

    def enroll_voice(self, app):
        if not self.config.verify_voice:
            raise RuntimeError('Avvia Nova con --verify-voice per registrare la voce.')
        from nova_core.speech.vad import record_utterance
        from nova_core.identity.speaker import ENROLL_SECONDS, EnrollmentMismatch
        import numpy as np
        # Drain outstanding inference before enrollment uses the same encoder.
        if getattr(self, '_voice_worker', None) is not None:
            self._voice_worker.close()
            self._voice_worker = None
        phrases = [
            'Nova, puoi spiegarmi come funziona il riconoscimento della voce?',
            'Vorrei sapere se Cerberus ha registrato qualcosa questa mattina.',
            'Ho finito di lavorare e adesso vorrei ascoltare un po’ di musica.']
        def capture(index, *, replacement=False):
            prompt = 'Ripeti solo questa frase' if replacement else 'Parla con il tuo tono abituale'
            pcm, capped = record_utterance(self.sd, app, self.config, device=MICROFONO,
                prompt=f'Campione {index + 1}/3. {prompt}: {phrases[index]}')
            app._check_open()
            if capped:
                raise ValueError('Campione troppo lungo. Profilo non modificato.')
            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            return self.speaker.embedding(audio, minimum=ENROLL_SECONDS)

        samples = []
        for index in range(len(phrases)):
            try:
                samples.append(capture(index))
            except ValueError:
                samples.append(capture(index, replacement=True))

        for attempt in range(2):
            try:
                with app._lock:
                    app._check_open()
                    self.speaker.enroll(samples)
                break
            except EnrollmentMismatch as exc:
                index = exc.retry_index
                if attempt or index is None:
                    app._publish('idle', 'Campioni non coerenti. Profilo invariato. '
                                 'Riprova in un luogo tranquillo, alla stessa distanza dal microfono.')
                    return
                # Never hold the desktop lock while waiting for microphone input.
                samples[index] = capture(index, replacement=True)
        app._publish('idle', 'Impronta vocale registrata. Puoi avviare una conversazione.')

    def turno(self, app):
        # Keep the existing worker interface; the data flow lives in nova.py.
        from nova import run_turn
        return run_turn(self, app)

    def _listen_and_transcribe(self, app):
        """Collect one transcript and its own voice decision concurrently."""
        from nova_core.speech.vad import record_utterance
        unlocked = not self.config.verify_voice or getattr(self, 'identity', None) == 'alberto'
        turn = None
        if not unlocked and getattr(self, 'speaker', None) is not None:
            from nova_core.identity.voice_turn import VoiceTurn, VoiceWorker
            if getattr(self, '_voice_worker', None) is None:
                self._voice_worker = VoiceWorker(self.speaker)
            turn = VoiceTurn(self._voice_worker)

        # Keep the last result visible until the next utterance actually starts.
        displayed = None
        def progress(endpoint):
            nonlocal displayed
            if turn is None:
                return
            turn.observe(endpoint)
            if displayed != turn.preview:
                displayed = turn.preview
                with app._lock:
                    app._check_open()
                    app._data.update(voice_preview=displayed, identity=None, memory_status='')
                    app._data['revision'] += 1

        with self.transcriber.session(language=self.config.language, check_open=app._check_open) as recognition:
            pcm, capped = record_utterance(
                self.sd, app, self.config, device=MICROFONO, on_audio=recognition.send,
                on_progress=progress)
            self._capture_finished = perf_counter()
            app._check_open()
            if turn is not None:
                turn.finish(pcm)
            app._publish("think", self.config.text("Completo la trascrizione…", "Finishing transcription…"))
            testo = recognition.finish()
        diagnostic(f"Chirp STT, attesa dopo cattura: {perf_counter() - self._capture_finished:.2f} s", flush=True)
        if capped:
            logging.warning("Nova: utterance reached safety limit %.1f s", self.config.max_turn_seconds)
        app._check_open()
        if unlocked:
            return testo, 'alberto'
        return testo, turn.result() if turn is not None else 'guest'

    def _apply_voice_identity(self, app, identity):
        """Resolve only final voice evidence, independently of the memory gate."""
        if identity == 'alberto' and (not self.config.verify_voice or getattr(self, 'identity', None) == 'alberto'):
            diagnostic('Memoria attiva per Alberto, ' + ('sessione verificata' if self.config.verify_voice
                                                        else 'verifica vocale disattivata'))
            with app._lock:
                app._check_open()
                self.identity = identity
                app._data.update(identity=identity, voice_preview=False)
                app._data['revision'] += 1
            return
        from nova_core.identity.speaker import CONTINUITY_SECONDS
        now = monotonic()
        previous = getattr(self, 'identity', None)
        until = getattr(self, '_personal_until', 0.)
        recent = previous in ('personal', 'alberto') and now < until
        evidence = identity
        if evidence == 'continuity_candidate' and recent:
            identity = 'personal'  # weak matches never extend the window
        elif evidence in ('personal', 'alberto'):
            until = now + CONTINUITY_SECONDS
        else:
            until = 0.
            identity = 'likely' if evidence == 'likely' else 'guest'

        # Never pass a private GPT chain, notes or pending save to name-only mode.
        def scope(value):
            return value if value in ('personal', 'alberto') else 'guest'

        expired = previous in ('personal', 'alberto') and not recent
        changed = previous is not None and (scope(previous) != scope(identity) or expired)
        paused = getattr(self, '_paused_request', None)
        if evidence in ('guest', 'likely'):
            paused = None
        elif changed and previous == 'alberto' and evidence in (
                'short', 'personal', 'continuity_candidate'):
            paused = changes.PausedRequest.from_memory(self.memory)
        if changed:
            self.begin_session()
        self._paused_request = paused
        diagnostic(f'Voce finale: evidenza={evidence}, dialogo={identity}, '
                   f'memoria={"attiva" if identity == "alberto" else "disattivata"}, '
                   f'continuità residua={max(0., until-now):.1f}s')
        with app._lock:
            app._check_open()
            if changed:
                app._reset_dialog('voice')
            self.identity = identity
            self._personal_until = until
            app._data.update(identity=identity, voice_preview=False)
            app._data['revision'] += 1

    def _route_memory(self, text):
        """Pause one request on uncertainty. Never replay a confirmation."""
        paused = getattr(self, '_paused_request', None)
        self._paused_request = None
        answer = changes.answer_text(text).casefold()
        owner = getattr(self, 'identity', None) == 'alberto' and hasattr(self, 'memory')
        explicit = changes.is_request(text)
        if paused and changes.cancellation(text):
            return text, 'Operazione annullata. Non ho cambiato nulla.'
        if paused and changes.monotonic() >= paused.expires:
            paused = None
        if answer == changes.RESUME:
            if not paused or not paused.request:
                return text, 'Non ci sono richieste da riprendere.'
            if not owner:
                self._paused_request = paused
                return text, 'Verifica vocale insufficiente. La richiesta resta sospesa.'
            paused.restore(self.memory)
            diagnostic('Memoria: richiesta ripresa dopo verifica vocale.')
            if changes.confirmation(paused.request):
                # Require a fresh, explicit confirmation after reading the preview again.
                return text, paused.proposal.prompt() if paused.proposal else 'Nessuna modifica in attesa.'
            return paused.request, None
        if owner:
            if paused and paused.proposal and changes.confirmation(text):
                paused.restore(self.memory)
                return text, paused.proposal.prompt()
            return text, None
        if paused and paused.request and not explicit:
            # Do not mistake unrelated conversation for a second answer.
            return text, None
        if explicit or (paused and paused.proposal):
            if paused is None:
                paused = changes.PausedRequest(changes.monotonic() + changes.TTL)
            paused.request = text
            self._paused_request = paused
            diagnostic('Memoria: richiesta sospesa, nessuna lettura o scrittura.')
            return text, ('Serve una verifica vocale completa. Per riprendere di’ '
                          '“Riprendi la gestione dei miei ricordi personali”.')
        return text, None

    def _prepare_reply(self, app, testo):
        """Prepara memoria e contesto per la domanda.

        Restituisce una risposta già registrata in cronologia per domande
        sull'identità o comandi di memoria; None se occorre interrogare GPT.
        In quel caso aggiorna il prompt con il contesto del turno corrente.
        """
        self._memory_context = ''
        self._memory_turn = None
        import re
        testo, notice = self._route_memory(testo)
        if notice:
            app._message('assistant', notice)
            return notice
        identity_question = re.sub(r'[^\w\s]', '', testo.casefold()).strip()
        identity_question = re.sub(r'\s+', ' ', identity_question)
        if identity_question.startswith('nova '):
            identity_question = identity_question[5:]
        if identity_question in {'chi sono', 'sai chi sono', 'come mi chiamo', 'ti ricordi come mi chiamo', 'qual è il mio nome', 'qual e il mio nome'}:
            identity = getattr(self, 'identity', None)
            if identity == 'alberto' and hasattr(self, 'memory'):
                self.memory.reset()
            if identity == 'personal':
                return self._accept_program_reply(
                    app, testo, 'La voce sembra quella di Alberto. La memoria personale è disattivata.')
            if identity in ('alberto', 'guest', 'likely'):
                if identity == 'alberto':
                    reply = ('Ti chiami Alberto. Ho riconosciuto la tua voce in questa conversazione.'
                             if self.config.verify_voice else
                             'Il profilo attivo è Alberto. La verifica vocale è disattivata.')
                else:
                    reply = 'Non ho verificato la tua identità. Questa è una conversazione ospite, senza memoria personale.'
                return self._accept_program_reply(app, testo, reply)
        context = ''
        management = changes.is_request(testo) or isinstance(
            getattr(getattr(self, 'memory', None), 'proposal', None), changes.Proposal)
        if getattr(self, 'identity', None) == 'alberto' and hasattr(self, 'memory'):
            try:
                self._memory_turn = self.memory.prepare('alberto', testo, self.messaggi[1:], app._check_open)
                context = self._memory_turn.context
                self._set_memory_status(app, self._memory_turn.status)
            except (Cancelled, Closed):
                raise
            except Exception as exc:
                self.memory.reset()
                stage = getattr(self.memory, 'last_stage', 'memoria')
                provider = re.search(r'(?:OpenAI|Jev) HTTP \d{3}', str(exc))
                reason = provider.group(0) if provider else type(exc).__name__
                detail = f'{stage}: {reason}'
                logging.warning('Nova: memoria non disponibile [%s]. Nessun nuovo ricordo salvato.', detail)
                self._set_memory_status(app, 'Errore memoria — ' + detail)
                if management:
                    return self._accept_program_reply(app, testo,
                        'Non riesco a gestire il ricordo in questo momento. Nessuna modifica.')
                app._publish('think', 'Memoria non disponibile; nessun nuovo ricordo salvato.')
                context = '{"memory_unavailable": true, "saved": false, "instruction": "Comunica che non hai salvato ricordi persistenti e non promettere di ricordare in conversazioni future."}'
            if self._memory_turn is not None and self._memory_turn.reply:
                app._check_open()
                self.memory.commit(self.identity, self._memory_turn, app._check_open)
                with app._lock:
                    app._check_open()
                    self._set_memory_status(app, self._memory_turn.status)
                    reply = self._memory_turn.reply
                    if self._memory_turn.clear_history:
                        # Old facts may still be in summaries, GPT continuation and UI.
                        self.llm = LunaBackend()
                        self.messaggi = [{'role': 'system', 'content': self._session_prompt()}]
                        app._reset_dialog('voice')
                        app._data.update(identity=self.identity, memory_status=self._memory_turn.status)
                        self._memory_turn = None
                        self.memory.reset()
                    elif not management:
                        # Keep archive listings and drafts out of future GPT requests.
                        self.messaggi += [{'role': 'user', 'content': testo}, {'role': 'assistant', 'content': reply}]
                    app._message('assistant', reply)
                return reply
        # Keep changing data out of the conversation fingerprint and session notes.
        self._memory_context = context
        self.messaggi[0] = {'role': 'system', 'content': self._session_prompt()}
        return None

    def _prepare_request(self, app, testo):
        """Combina il contesto preparato e la cronologia con la nuova domanda, senza salvarla ancora."""
        app._publish("think", self.config.text("Sto preparando la risposta…", "Preparing a response…"))
        # Commit a complete pair only after the request succeeds.
        return self.messaggi + [{"role": "user", "content": testo}]

    def _voice_context(self):
        return TurnContext(self.config.language, "voice", getattr(self, "identity", None),
                           getattr(self, "_memory_context", ""))

    def _generate_reply(self, app, richiesta):
        """Richiede una risposta completa a GPT; controlla stop e troncamento prima di restituirla."""
        inizio = perf_counter()
        risposta = self.llm.chat(model=MODEL, messages=richiesta, check_open=app._check_open,
                                 turn_context=self._voice_context())
        app._check_open()
        diagnostic(f"Tempo LLM ({MODEL}): {perf_counter() - inizio:.2f} s", flush=True)
        if getattr(risposta,"done_reason",None) == "length":
            raise RuntimeError("LLM response reached its token limit; try a shorter request")
        return risposta

    def _accept_reply(self, app, richiesta, risposta):
        """Valida la risposta, conferma la memoria e aggiorna la cronologia; restituisce il testo."""
        testo_risposta = risposta.message.content
        if not isinstance(testo_risposta, str) or not testo_risposta.strip():
            raise RuntimeError(self.config.text(
                "Il modello non ha restituito una risposta testuale valida.",
                "The model did not return a valid text response."))
        app._check_open()
        if getattr(self, '_memory_turn', None) is not None:
            try:
                self.memory.commit(getattr(self, 'identity', None), self._memory_turn, app._check_open)
            except (Cancelled, Closed):
                raise
            except Exception as exc:
                # An optional write must not discard a completed conversational reply.
                logging.warning('Nova: salvataggio non verificato [%s]', type(exc).__name__)
                self._memory_turn.status = 'Errore memoria — salvataggio non verificato'
            self._set_memory_status(app, self._memory_turn.status)
        with app._lock:
            app._check_open()
            self.llm.commit_response(risposta)
            self.messaggi = richiesta + [{"role": "assistant", "content": testo_risposta}]
            app._message("assistant", testo_risposta)
        return testo_risposta

    def _finish_playback(self, app, notice):
        pending = getattr(getattr(self, '_memory_turn', None), 'followup', '')
        if pending and isinstance(pending, str):
            app._check_open()
            app._message('assistant', pending)
            if notice is None:
                return self._play_texts(app, [pending])
        return notice

    def _gpt_stream_turn(self, app, richiesta):
        """Genera e pronuncia le frasi in streaming; valida e salva la risposta completa alla fine."""
        with self.llm.stream_chat(model=MODEL, messages=richiesta,
                                  turn_context=self._voice_context(), check_open=app._check_open) as stream:
            def accept():
                if stream.error is not None:
                    raise stream.error
                if stream.result is None:
                    raise RuntimeError("GPT non ha completato la risposta.")
                self._accept_reply(app, richiesta, stream.result)
                diagnostic(f"Tempo LLM ({MODEL}, streaming): {stream.request_seconds:.2f} s", flush=True)
            notice = self._play_texts(app, stream, on_complete=accept)
        return self._finish_playback(app, notice)

    def _spoken_text(self, text):
        spoken = self.emoji.replace_emoji(text, replace=" ").replace("*", "")
        return normalize_speech_numbers(" ".join(spoken.split()), self.config.language)

    def _play_texts(self, app, texts, on_complete=None):
        """Sintetizza e riproduce i testi; restituisce un avviso se manca audio o la riproduzione ha interruzioni."""
        from contextlib import closing
        from itertools import chain
        from nova_core.speech.audio import StreamingSpeech
        from nova_core.speech.chirp import SAMPLE_RATE

        def sentences():
            for text in texts:
                app._check_open()
                spoken = self._spoken_text(text)
                if spoken:
                    yield spoken

        voice_text = sentences()
        first_sentence = next(voice_text, None)
        if first_sentence is None:
            if on_complete is not None:
                on_complete()
            return TurnNotice(self.config.text("Risposta ricevuta, senza testo da leggere.", "Response received, with no text to speak."))

        app._publish("think", self.config.text("Sintesi della voce Achernar…", "Generating speech with Achernar…"))
        start = perf_counter()
        heard = False
        with StreamingSpeech(self.sd, app, USCITA, startup_seconds=.3) as playback:
            def captioned_sentences():
                for sentence in chain([first_sentence], voice_text):
                    playback.captions.append(sentence)
                    yield sentence

            expired = False
            try:
                with closing(self.voce.stream(captioned_sentences())) as blocks:
                    for samples in blocks:
                        app._check_open()
                        if not heard:
                            diagnostic(f"Chirp, primo blocco: {perf_counter() - start:.3f} s", flush=True)
                            heard = True
                        was_started = playback.started
                        playback.push(samples.astype("float32") / 32768, SAMPLE_RATE)
                        if playback.started and not was_started:
                            self._log_chirp_playback(start)
            except SpeechDeadline as exc:
                app._check_open()
                expired = True
                logging.warning('%s, audio ricevuto=%s', exc, heard)
            except Exception:
                # A cancelled RPC can surface as a transport error during Stop.
                app._check_open()
                raise
            app._check_open()
            if on_complete is not None:
                if expired:
                    # Drain the bounded GPT queue independently of the failed
                    # gRPC request iterator. Only accept a complete GPT result.
                    for _ in texts:
                        app._check_open()
                on_complete()
            was_started = playback.started
            playback.finish()
            if playback.started and not was_started:
                self._log_chirp_playback(start)
            diagnostic(f"Chirp, interruzioni audio: {playback.underruns + playback.device_underflows}", flush=True)
        if expired:
            return TurnNotice(self.config.text(
                "Tempo scaduto per la voce. Puoi leggere la risposta nella trascrizione.",
                "Speech timed out. You can read the reply in the transcript."))
        if not heard:
            return TurnNotice(self.config.text("Risposta ricevuta, senza audio da riprodurre.", "Response received, with no audio to play."))
        if playback.underruns or playback.device_underflows:
            return TurnNotice(self.config.text("Risposta terminata con interruzioni audio rilevate.", "Response finished with audio interruptions detected."))

    def _log_chirp_playback(self, start):
        now = perf_counter()
        diagnostic(f"Chirp, avvio riproduzione: {now - start:.3f} s", flush=True)
        if hasattr(self, "_capture_finished"):
            diagnostic(f"Dalla cattura conclusa alla voce: {now - self._capture_finished:.3f} s", flush=True)


class Cancelled(Exception):
    pass


class Closed(Exception):
    pass
