"""Estimate word position from the output clock, without retaining speech audio."""
from bisect import bisect_right
from threading import Lock


class Captions:
    """Chirp's PCM stream has no word marks. Weight text by length and skip quiet frames."""

    def __init__(self):
        self.lock = Lock()
        self.text = ''
        self.starts = []
        self.expected = 0.0
        self.frames = [0]
        self.levels = [0.0]
        self.voiced = [0.0]
        self.finished = False
        self.position = 0.0
        self.anchor = (0.0, 0.0)

    def append(self, text):
        # The TTS client may consume the request iterator on another thread.
        with self.lock:
            words = text.split()
            self.text = (self.text + ' ' + ' '.join(words)).strip()
            for word in words:
                self.starts.append(self.expected)
                self.expected += .10 + .045 * max(1, sum(c.isalnum() for c in word))

    def measure(self, samples, rate):
        # Producer side only, never on the PortAudio callback thread.
        import numpy as np
        step = max(1, round(rate * .02))
        starts = np.arange(0, len(samples), step)
        if not len(starts):
            return
        sizes = np.diff(np.append(starts, len(samples)))
        rms = np.sqrt(np.add.reduceat(samples * samples, starts) / sizes)
        with self.lock:
            for size, level in zip(sizes.tolist(), rms.tolist()):
                self.frames.append(self.frames[-1] + size)
                self.levels.append(min(1., level * 10))
                self.voiced.append(self.voiced[-1] + (size / rate if level > .004 else 0.))

    def finish(self):
        with self.lock:
            self.finished = True

    def snapshot(self, frame):
        with self.lock:
            if not self.starts:
                return None
            i = bisect_right(self.frames, frame) - 1
            elapsed = self.voiced[i]
            if self.finished:
                # Fit the remaining words to the now known duration, without rewinding.
                start, position = self.anchor
                remaining = self.voiced[-1] - start
                if remaining > 0:
                    self.position = max(self.position, position +
                                        (self.expected - position) * (elapsed - start) / remaining)
            else:
                # A late sentence must not inherit excess elapsed time from the previous one.
                start, position = self.anchor
                self.position = min(position + max(0., elapsed - start), self.expected)
                self.anchor = elapsed, self.position
            current = bisect_right(self.starts, self.position) - 1 if elapsed else -1
            return dict(text=self.text, index=current, level=self.levels[i])
