"""One locally paired device. No network registration or transferable session token."""
import base64
import hashlib
import hmac
from pathlib import Path
import secrets
from threading import Event
from time import monotonic

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

PREFIX = b'Nova/v1/alberto/unlock\x00'
CHALLENGE_SECONDS = 45
SESSION_SECONDS = 900
IDLE_SECONDS = 180


class Locked(Exception):
    pass


def encode(data):
    return base64.b64encode(data).decode('ascii')


def public_key(raw):
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError('Expected an uncompressed X9.63 P-256 public key.')
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


class Pairing:
    def __init__(self, path):
        self.path = Path(path)

    def enroll(self, key, fingerprint):
        raw = base64.b64decode(key, validate=True)
        public_key(raw)
        if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), fingerprint.lower()):
            raise ValueError('Fingerprint mismatch.')
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        # Exclusive creation. A fresh generation invalidates even a re-paired key.
        with self.path.open('xb') as f:
            f.write(secrets.token_bytes(32) + raw)

    def revoke(self):
        self.path.unlink(missing_ok=True)

    def current(self):
        try:
            raw = self.path.read_bytes()
        except OSError:
            raise Locked from None
        if len(raw) != 97:
            raise Locked
        return raw


class Challenge:
    def __init__(self, pairing):
        self.pairing = pairing
        self.record = pairing.current()
        self.nonce = secrets.token_bytes(32)
        self.deadline = monotonic() + CHALLENGE_SECONDS

    def key_hint(self):
        # Select among historical keys on the phone without sending a stable identifier.
        # This is public metadata, never a proof of possession.
        return encode(hashlib.sha256(self.nonce + self.record[32:]).digest())

    def verify(self, signature):
        nonce, self.nonce = self.nonce, None
        if not nonce or monotonic() >= self.deadline or self.record != self.pairing.current():
            raise Locked
        try:
            key = public_key(self.record[32:])
            key.verify(base64.b64decode(signature, validate=True), PREFIX + nonce,
                       ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError, TypeError):
            raise Locked from None
        return Lease(self.pairing, self.record)


class Lease:
    def __init__(self, pairing, record):
        self.pairing = pairing
        self.record = record
        self.stopped = Event()
        self.expires = monotonic() + SESSION_SECONDS

    def check(self):
        if self.stopped.is_set() or monotonic() >= self.expires or self.pairing.current() != self.record:
            raise Locked
