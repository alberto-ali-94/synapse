"""One bounded inference worker. No worker can mutate conversation state."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import logging
from threading import BoundedSemaphore
from time import monotonic

from nova_core.console import diagnostic
from nova_core.identity.speaker import InsufficientSpeech


class VoiceWorker:
    def __init__(self, verifier):
        self.verifier = verifier
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='nova-speaker')
        self.slots = BoundedSemaphore(2)  # one running job and one queued final check

    def submit(self, pcm):
        if not self.slots.acquire(blocking=False):
            return None
        try:
            job = self.pool.submit(self._check, pcm)
        except Exception:
            self.slots.release()
            raise
        job.add_done_callback(lambda _: self.slots.release())
        return job

    def _check(self, pcm):
        import numpy as np
        try:
            waveform = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
            return self.verifier.verify(waveform)
        except InsufficientSpeech:
            return 'short'
        except ValueError as exc:
            diagnostic(f'Voce non confermata: {exc}')
        except Exception as exc:
            logging.warning('Verifica vocale indisponibile (%s)', type(exc).__name__)
        return 'guest'

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)


class VoiceTurn:
    """Only a final sample can grant recognition. Never combine different turns."""
    def __init__(self, worker):
        self.worker = worker
        self.job = None
        self.pause = False
        self.preview = False
        self.deadline = 0

    def observe(self, endpoint):
        # Called on the capture consumer, never the sounddevice callback.
        if endpoint.quiet_frames == 0:
            self.pause = False
        if self.job is not None and self.job.done():
            self.preview = self.job.result() in ('likely', 'personal', 'alberto')
        if endpoint.quiet_frames == 4:
            # 120 ms covers the verifier's 90 ms of trailing context.
            if self.job is not None:
                self.job.cancel()
            self.job = self.worker.submit(b''.join(endpoint.frames))
            self.pause = self.job is not None
        elif (not endpoint.quiet_frames and endpoint.speech_frames in (30, 50, 80)
              and (self.job is None or self.job.done())):
            self.job = self.worker.submit(b''.join(endpoint.frames))

    def finish(self, pcm):
        if not self.pause:
            if self.job is not None:
                self.job.cancel()
            self.job = self.worker.submit(pcm)
        self.deadline = monotonic() + 0.12

    def result(self):
        if self.job is None:
            return 'guest'
        try:
            return self.job.result(timeout=max(0, self.deadline - monotonic()))
        except TimeoutError:
            self.job.cancel()
            return 'guest'
