"""Local speaker enrollment/verification; imports perform no model loading."""
from nova_core.console import diagnostic
from pathlib import Path
import os

MODEL = 'speechbrain/spkrec-ecapa-voxceleb'
SAMPLE_RATE = 16000
PREVIEW_SECONDS = .9
# Dialogue only. These thresholds never grant access to personal memory.
DIALOGUE_THRESHOLD = .60
CONTINUITY_THRESHOLD = .45
CONTINUITY_SECONDS = 60
MIN_SECONDS = 1.8
ENROLL_SECONDS = 2.5
FRAME_SECONDS = .03
# Conservative starting value, NOT a calibrated authentication guarantee.
MATCH_THRESHOLD = .65
SHORT_MATCH_THRESHOLD = .68
# A near miss is uncertain, not evidence that another speaker is present.
UNCERTAIN_MARGIN = .10


class EnrollmentMismatch(ValueError):
    """Retry only the sample outside the closest consistent pair."""
    def __init__(self, retry_index):
        self.retry_index = retry_index
        super().__init__('Campioni vocali incoerenti. Profilo non modificato.')


class InsufficientSpeech(ValueError):
    """The utterance is too short to identify a speaker."""


class VoiceUncertain(ValueError):
    """No positive match for this turn."""


def create_verifier(directory):
    backend = os.getenv('NOVA_SPEAKER', 'ecapa').lower()
    if backend == 'ecapa':
        return SpeakerVerifier(directory)
    if backend == 'campplus':
        return CampPlusVerifier(Path(directory) / 'campplus')
    raise ValueError('NOVA_SPEAKER must be ecapa or campplus')


class SpeakerVerifier:
    model = MODEL
    enrollment_threshold = .65

    def __init__(self, directory):
        import numpy as np
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        self.np, self.torch = np, torch
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / 'alberto.npz'
        self.encoder = EncoderClassifier.from_hparams(
            source=MODEL, savedir=str(self.directory / 'model'), run_opts={'device': 'cpu'})

    @property
    def enrolled(self):
        return self.path.is_file()

    def embedding(self, waveform, *, minimum=MIN_SECONDS):
        np = self.np
        signal = np.asarray(waveform, dtype=np.float32)
        if signal.ndim != 1 or len(signal) < SAMPLE_RATE * minimum:
            raise InsufficientSpeech('Voce effettiva troppo breve.')
        if not np.isfinite(signal).all():
            raise ValueError('Audio non valido.')
        speech, seconds = self._speech_sample(signal)
        diagnostic(f'Qualita voce: durata={len(signal) / SAMPLE_RATE:.2f}s, '
                   f'parlato={seconds:.2f}s', flush=True)
        if seconds < minimum:
            raise InsufficientSpeech('Voce effettiva troppo breve.')
        if float(np.sqrt(np.mean(speech ** 2))) < .003:
            raise ValueError('Audio insufficiente per verificare la voce.')
        self.last_speech_seconds = seconds
        value = self._encode(speech)
        norm = float(np.linalg.norm(value))
        if not norm or not np.isfinite(value).all():
            raise ValueError('Impronta vocale non valida.')
        return value / norm

    def _encode(self, speech):
        with self.torch.inference_mode():
            value = self.encoder.encode_batch(self.torch.from_numpy(speech).unsqueeze(0))
        return value.detach().cpu().numpy().reshape(-1).astype(self.np.float32)

    def _speech_sample(self, signal):
        """Keep 90 ms of context around speech, excluding long pauses and endpoint padding."""
        import webrtcvad
        np = self.np
        frame = round(SAMPLE_RATE * FRAME_SECONDS)
        frames = signal[:len(signal) // frame * frame].reshape(-1, frame)
        pcm = (frames * 32768).clip(-32768, 32767).astype(np.int16)
        vad = webrtcvad.Vad(2)
        voiced = np.array([vad.is_speech(block.tobytes(), SAMPLE_RATE) for block in pcm])
        # Context preserves consonants, but never counts towards the minimum.
        keep = np.convolve(voiced, np.ones(7, dtype=int), mode='same') > 0
        seconds = round(int(voiced.sum()) * FRAME_SECONDS, 2)
        return frames[keep].reshape(-1), seconds

    def _consistent(self, scores):
        return min(scores) >= self.enrollment_threshold

    def enroll(self, embeddings):
        np = self.np
        if len(embeddings) != 3:
            raise ValueError('Sono necessari tre campioni vocali.')
        values = np.stack(embeddings)
        if (values.ndim != 2 or not np.isfinite(values).all()
                or not np.allclose(np.linalg.norm(values, axis=1), 1., atol=1e-4)):
            raise ValueError('Impronte vocali non valide. Profilo non modificato.')
        pairs = ((0, 1), (0, 2), (1, 2))
        scores = [float(values[i] @ values[j]) for i, j in pairs]
        diagnostic(f'Registrazione {self.model}: 1-2={scores[0]:.4f}, 1-3={scores[1]:.4f}, '
                   f'2-3={scores[2]:.4f}, soglia={self.enrollment_threshold:.2f}')
        if not self._consistent(scores):
            retry = None
            if max(scores) >= self.enrollment_threshold:
                i, j = pairs[int(np.argmax(scores))]
                retry = next(k for k in range(3) if k not in (i, j))
            raise EnrollmentMismatch(retry)
        mean = values.mean(axis=0)
        mean /= np.linalg.norm(mean)
        temporary = self.path.with_suffix('.tmp')
        try:
            with temporary.open('wb') as target:
                os.chmod(temporary, 0o600)
                np.savez(target, embedding=mean, model=np.array(self.model))
            os.replace(temporary, self.path)
            diagnostic(f'Registrazione {self.model}: profilo salvato.')
        finally:
            temporary.unlink(missing_ok=True)

    def verify(self, waveform):
        self.last_score = None
        if not self.enrolled:
            diagnostic('Verifica voce: profilo assente; sessione ospite.', flush=True)
            return 'guest'
        self.last_speech_seconds = 0.
        value = self.embedding(waveform, minimum=PREVIEW_SECONDS)
        threshold = SHORT_MATCH_THRESHOLD if self.last_speech_seconds < ENROLL_SECONDS else MATCH_THRESHOLD
        with self.np.load(self.path, allow_pickle=False) as data:
            reference = data['embedding']
            if str(data['model']) != self.model or reference.shape != value.shape:
                raise ValueError('Profilo vocale incompatibile: registralo nuovamente.')
            if not self.np.isfinite(reference).all() or not self.np.isclose(self.np.linalg.norm(reference), 1., atol=1e-4):
                raise ValueError('Profilo vocale non valido.')
            score = float(value @ reference)
        self.last_score = score
        if self.model == MODEL:
            if self.last_speech_seconds >= MIN_SECONDS and score >= threshold:
                result = 'alberto'
            elif score >= DIALOGUE_THRESHOLD:
                result = 'personal'
            elif score >= CONTINUITY_THRESHOLD:
                result = 'continuity_candidate'
            else:
                result = 'guest'
        else:
            result = ('likely' if score >= threshold else
                      'uncertain' if score >= MATCH_THRESHOLD - UNCERTAIN_MARGIN else 'guest')
        diagnostic(f'Verifica voce: esito={result}, similarita={score:.4f}, '
                   f'soglia modello={threshold:.4f}, parlato={self.last_speech_seconds:.2f}s')
        if result == 'uncertain':
            raise VoiceUncertain('Voce incerta.')
        return result


class CampPlusVerifier(SpeakerVerifier):
    """Experimental local backend with its own enrollment and no memory access."""
    # Experimental enrollment only. Matching and memory policy are separate.
    enrollment_threshold = .60
    model = '3dspeaker_speech_campplus_sv_en_voxceleb_16k'

    def _consistent(self, scores):
        # For unit vectors, cos(a, b+c) = (ab+ac) / sqrt(2+2bc).
        # Each sample is compared with a reference that excludes itself.
        ab, ac, bc = scores
        if max(scores) < self.enrollment_threshold or min(scores) < .55:
            diagnostic('CAM++: serve una coppia >= 0.60 e nessuna sotto 0.55.')
            return False
        checks = ((ab+ac)/(2+2*bc)**.5, (ab+bc)/(2+2*ac)**.5, (ac+bc)/(2+2*ab)**.5)
        diagnostic('CAM++: confronto con le altre due frasi: ' +
                   ', '.join(f'{v:.4f}' for v in checks))
        return min(checks) >= self.enrollment_threshold

    def __init__(self, directory):
        import numpy as np
        import sherpa_onnx
        from nova_core.paths import ROOT_DIR
        self.np = np
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / 'alberto.npz'
        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(ROOT_DIR / '.models' / 'campplus.onnx'), num_threads=2)
        if not config.validate():
            raise ValueError('Modello CAM++ non disponibile.')
        self.encoder = sherpa_onnx.SpeakerEmbeddingExtractor(config)

    def _encode(self, speech):
        stream = self.encoder.create_stream()
        stream.accept_waveform(SAMPLE_RATE, speech)
        return self.np.asarray(self.encoder.compute(stream), dtype=self.np.float32)
