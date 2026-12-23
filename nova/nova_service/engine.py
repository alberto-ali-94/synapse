"""Headless conversation runtime. Only the authenticated session owns the archive."""
from contextlib import closing

import emoji

from nova_core.speech.chirp import ChirpVoice
from nova_core.conversation.context import TurnContext
from nova_core.conversation.gpt_backend import (LunaBackend, MODEL, REASONING_EFFORT, STRUCTURED_TOKEN_LIMIT,
                                   load_key, parse_response)
from nova_core.conversation.llm import voice_prompt
from nova_core.memory.memory_classifier import JevClassifier
from nova_core.memory.memory_extraction import EXTRACTION_FORMAT
from nova_core.paths import ROOT_DIR
from nova_core.memory.persistent_memory import MemoryStore, PersonalMemory, USER_ID
from nova_core.speech.speech_text import normalize_speech_numbers
from nova_core.speech.transcription import ChirpTranscriber


def extract(prompt, data, check):
    payload = dict(model=MODEL, instructions=prompt, input=[dict(role='user', content=data)],
                   reasoning=dict(effort=REASONING_EFFORT), max_output_tokens=STRUCTURED_TOKEN_LIMIT,
                   store=False, text=dict(format=EXTRACTION_FORMAT))
    result = LunaBackend()._request(payload, load_key(), check, 'estrazione ricordi')
    return parse_response(result, phase='estrazione ricordi').message.content


class MobileContext(TurnContext):
    """Both input modes belong to one personal session on the phone."""
    def snapshot(self, now=None):
        data = super().snapshot(now)
        data['channel'] = 'mobile'
        return data


class Runtime:
    """A single E5 and Qdrant instance shared across sequential sessions."""
    def __init__(self, archive):
        load_key()
        self.store = MemoryStore(archive)
        self.classifier = JevClassifier(ROOT_DIR / 'config.toml')
        self.memory = PersonalMemory(self.store, self.classifier, extract, background=True)
        self.transcriber = None
        self.voice = None

    def session(self):
        return Conversation(self)

    def close(self):
        self.memory.close()


class Conversation:
    def __init__(self, runtime):
        self.runtime = runtime
        self.llm = LunaBackend()
        self.memory = runtime.memory
        self.memory.reset()
        self.history = []
        self.last_request = None

    def close(self):
        self.memory.reset()
        self.history.clear()
        self.last_request = None

    def discard_pending(self):
        self.memory.reset()
        self.last_request = None

    def generate(self, request, context, emit, check):
        try:
            return self.llm.chat(model=MODEL, messages=request, check_open=check,
                                 turn_context=context,
                                 on_text=lambda delta: emit(dict(type='delta', text=delta)))
        except RuntimeError:
            check()
            emit(dict(type='error', code='generation_failed'))
            return None

    def regenerate(self, emit, check):
        if self.last_request is None:
            emit(dict(type='error', code='unavailable'))
            return
        request, context = self.last_request
        response = self.generate(request, context, emit, check)
        if response is None:
            return
        check(commit=True)
        self.llm.commit_response(response)
        self.history[-1] = dict(role='assistant', content=response.message.content)
        emit(dict(type='reply', text=response.message.content, regenerable=True))

    def turn(self, text, chunks, emit, check, voice='Achernar'):
        self.last_request = None
        check()
        audio = text is None
        if audio:
            if self.runtime.transcriber is None:
                self.runtime.transcriber = ChirpTranscriber()
            with self.runtime.transcriber.session(language='it', check_open=check) as stt:
                for chunk in chunks:
                    stt.send(chunk)
                text = stt.finish()
            check()
            if not text:
                emit({'type':'error', 'code':'no_speech'})
                return
            emit({'type':'transcript', 'text':text})

        turn = self.memory.prepare(USER_ID, text, self.history, check)
        check()
        if turn.reply is not None:
            check(commit=True)
            self.memory.commit(USER_ID, turn, check)
            if turn.clear_history:
                self.llm = LunaBackend()
                self.history.clear()
                self.memory.reset()
                emit({'type':'history.cleared'})
            reply = turn.reply
        else:
            prompt = (voice_prompt('it') + '\nProfilo Alberto sbloccato sul dispositivo personale. '
                      'Non dichiarare di aver riconosciuto la voce.')
            request = [dict(role='system', content=prompt), *self.history, dict(role='user', content=text)]
            # Personal mobile text and speech share the authenticated conversation.
            context = MobileContext('it', 'voice', USER_ID, turn.context)
            response = self.generate(request, context, emit, check)
            if response is None:
                self.discard_pending()
                return
            check(commit=True)
            try:
                self.memory.commit(USER_ID, turn, check)
            except Exception:
                check()
                turn.status = 'Salvataggio non verificato'
            check()
            self.llm.commit_response(response)
            reply = response.message.content
            self.history.extend([request[-1], dict(role='assistant', content=reply)])
            # Keep complete pairs and bound retained text even during a very active session.
            del self.history[:-80]
            if not audio and not turn.followup:
                self.last_request = (request, context)
        check()
        event = dict(type='reply', text=reply, memory=turn.status)
        if self.last_request:
            event['regenerable'] = True
        if turn.followup:
            event['followup'] = turn.followup
        emit(event)
        if audio:
            try:
                if self.runtime.voice is None:
                    self.runtime.voice = ChirpVoice('it-IT')
                spoken = emoji.replace_emoji(' '.join([reply, turn.followup]), replace=' ').strip()
                spoken = normalize_speech_numbers(spoken.replace('*', ''), 'it')
                with closing(self.runtime.voice.stream([spoken], voice=voice)) as blocks:
                    for samples in blocks:
                        check()
                        pcm = samples.astype('<i2', copy=False).tobytes()
                        for start in range(0, len(pcm), 8192):
                            emit(pcm[start:start+8192])
            except Exception:
                check()
                emit({'type':'error', 'code':'audio_unavailable'})
