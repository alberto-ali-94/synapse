"""One private mobile session per process. All network traffic uses TLS."""
import asyncio
import json
import logging
import queue
import ssl
from threading import Lock
from time import monotonic

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from nova_core.console import EVENT

from . import __version__
from .auth import Challenge, Locked, encode, IDLE_SECONDS, CHALLENGE_SECONDS, SESSION_SECONDS

PATH = '/v1/session'
MAX_AUDIO = 60 * 16_000 * 2
LOG = logging.getLogger('nova.mobile')
LOG.setLevel(EVENT)


def trace(stage, event, seq=0):
    # Fixed labels and validated counters only. No frames, signatures or exception text.
    LOG.log(EVENT, 'NovaLink stage=%s event=%s seq=%d', stage, event, seq)


class TurnCancelled(Exception):
    """Stop one turn without invalidating the authenticated session."""


class ProtocolError(Exception):
    pass


def unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ProtocolError
    return data


def message(raw):
    if not isinstance(raw, str) or len(raw) > 32768:
        raise ProtocolError
    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise ProtocolError from None
    if not isinstance(data, dict) or not isinstance(data.get("type"), str):
        raise ProtocolError
    return data


async def send(ws, data):
    async with asyncio.timeout(8):
        await ws.send(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False))


async def incoming(ws, lease, timeout):
    deadline = monotonic() + timeout
    while True:
        lease.check()
        if monotonic() >= deadline:
            raise Locked
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=min(1., deadline-monotonic()))
        except TimeoutError:
            continue
        lease.check()
        if isinstance(raw, bytes):
            return raw
        data = message(raw)
        if data['type'] == 'lock':
            raise Locked
        return data


def is_cancel(data, seq):
    return (isinstance(data, dict) and type(data.get('seq')) is int
            and data == {'type': 'turn.cancel', 'seq': seq})


async def run_turn(ws, lease, session, seq, data):
    if not isinstance(data, dict):
        raise ProtocolError
    kind = data['type']
    if kind not in ('text', 'voice.start', 'regenerate'):
        raise ProtocolError
    fields = {'type', 'seq'}
    if kind == 'text':
        fields.add('text')
    if kind == 'voice.start' and 'voice' in data:
        fields.add('voice')
    if data.keys() != fields:
        raise ProtocolError
    if data.get('voice', 'Achernar') not in ('Achernar', 'Charon'):
        raise ProtocolError
    if type(data['seq']) is not int or data['seq'] != seq:
        raise ProtocolError
    text = data.get('text')
    if kind == 'text' and (not isinstance(text, str) or not text.strip() or len(text) > 4000):
        raise ProtocolError

    trace('voice' if kind == 'voice.start' else 'receiveText', 'accepted', seq)
    loop = asyncio.get_running_loop()
    pcm = queue.Queue(maxsize=100)

    # Serialize cancellation with the first irreversible change to session state.
    gate = Lock()
    cancelled = False
    committing = False
    deadline = monotonic() + (185 if kind == 'voice.start' else 120)

    def check(*, commit=False):
        nonlocal committing
        lease.check()
        if monotonic() >= deadline:
            raise Locked
        with gate:
            if cancelled:
                raise TurnCancelled
            if commit:
                committing = True

    def chunks():
        while True:
            check()
            try:
                chunk = pcm.get(timeout=.1)
            except queue.Empty:
                continue
            if chunk is TurnCancelled:
                raise TurnCancelled
            if chunk is None:
                return
            yield chunk

    audio_bytes = 0

    def emit(frame):
        nonlocal audio_bytes
        check()
        if isinstance(frame, bytes):
            audio_bytes += len(frame)
            if audio_bytes > 180 * 24_000 * 2:
                raise ValueError('Audio duration limit')
        if not isinstance(frame, bytes):
            frame = dict(frame, seq=seq)
        future = asyncio.run_coroutine_threadsafe(send(ws, frame), loop)
        try:
            future.result(timeout=10)
        except TimeoutError:
            future.cancel()
            raise

    # Read concurrently so a closed phone connection invalidates in-flight work.
    def process():
        if kind == 'regenerate':
            session.regenerate(emit, check)
        elif 'voice' in data:
            session.turn(text, chunks(), emit, check, voice=data['voice'])
        else:
            session.turn(text, chunks(), emit, check)

    worker = asyncio.create_task(asyncio.to_thread(process))
    reader = None
    recording = kind == 'voice.start'
    total = 0
    cancel_received = False
    recording_deadline = monotonic() + 65
    try:
        while True:
            remaining = deadline - monotonic()
            if recording:
                remaining = min(remaining, 10, recording_deadline - monotonic())
            reader = asyncio.create_task(incoming(ws, lease, remaining))
            done, _ = await asyncio.wait([worker, reader], return_when=asyncio.FIRST_COMPLETED)
            if reader not in done:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                reader = None
                break
            frame = reader.result()
            if kind != 'voice.start' and is_cancel(frame, seq) and not cancel_received:
                cancel_received = True
                with gate:
                    cancelled = not committing
                continue
            if not recording or monotonic() > recording_deadline:
                raise ProtocolError
            if isinstance(frame, bytes):
                total += len(frame)
                if not frame or len(frame) % 2 or len(frame) > 8192 or total > MAX_AUDIO:
                    raise ProtocolError
                pcm.put_nowait(frame)
            else:
                if frame.keys() != {'type'}:
                    raise ProtocolError
                marker = frame['type']
                if marker == 'voice.cancel':
                    pcm.put_nowait(TurnCancelled)
                elif marker == 'voice.end' and total:
                    pcm.put_nowait(None)
                else:
                    raise ProtocolError
                recording = False
                deadline = monotonic() + 120
        try:
            await worker
        except TurnCancelled:
            lease.check()
            if kind == 'text':
                session.discard_pending()
            await send(ws, dict(type='error', code='cancelled', seq=seq))
        lease.check()
        await send(ws, dict(type='done', seq=seq))
        trace('voice' if kind == 'voice.start' else 'sendText', 'done', seq)
    except BaseException:
        lease.stopped.set()
        # If a provider is still unwinding, close promptly. For a finished worker,
        # propagate its exception so handle() can distinguish 1011 from 1008.
        if not worker.done():
            await ws.close(1008, 'locked')
        raise
    finally:
        if reader:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        await asyncio.gather(worker, return_exceptions=True)


class Service:
    def __init__(self, pairing, runtime):
        self.pairing = pairing
        self.runtime = runtime
        self.busy = False
        self.pending = 0

    async def handle(self, ws):
        stage = 'webSocket'
        trace(stage, 'open')
        if ws.request.path != PATH or self.pending >= 4:
            trace(stage, 'unavailable')
            await ws.close(1008, 'unavailable')
            return
        try:
            self.pending += 1
            try:
                stage = 'challenge'
                challenge = Challenge(self.pairing)
                await send(ws, dict(type='challenge', nonce=encode(challenge.nonce),
                                    key_hint=challenge.key_hint(), expires_in=CHALLENGE_SECONDS))
                trace(stage, 'sent')
                stage = 'authentication'
                proof = message(await asyncio.wait_for(ws.recv(), CHALLENGE_SECONDS))
                if proof.keys() != {'type', 'signature'}:
                    raise ProtocolError
                if proof['type'] != 'unlock' or not isinstance(proof['signature'], str):
                    raise Locked
                lease = challenge.verify(proof['signature'])
                trace(stage, 'verified')
            finally:
                self.pending -= 1
            stage = 'ready'
            if self.busy:
                trace(stage, 'busy')
                await ws.close(1013, 'busy')
                return
            self.busy = True
            try:
                lease.check()
                session = self.runtime.session()
                try:
                    await send(ws, dict(type='ready', profile='alberto', idle=IDLE_SECONDS,
                                        lifetime=SESSION_SECONDS, version=1, backend=__version__,
                                        features=['turn.cancel', 'regenerate', 'voice.select']))
                    trace(stage, 'sent')
                    seq = 1
                    while True:
                        stage = 'receive'
                        raw = await incoming(ws, lease, IDLE_SECONDS)
                        # A single cancellation may cross the final done frame.
                        if seq > 1 and is_cancel(raw, seq - 1):
                            raw = await incoming(ws, lease, IDLE_SECONDS)
                        stage = 'turn'
                        await run_turn(ws, lease, session, seq, raw)
                        seq += 1
                finally:
                    lease.stopped.set()
                    session.close()
            finally:
                self.busy = False
        except (ProtocolError, Locked, TimeoutError, queue.Full, ConnectionClosed) as exc:
            trace(stage, type(exc).__name__)
            await ws.close(1008, 'locked')
        except Exception as exc:
            LOG.error('NovaLink stage=%s event=failed error=%s', stage, type(exc).__name__)
            await ws.close(1011, 'service error')

    def listen(self, host, port, cert, key):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.maximum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(cert, key)
        return serve(self.handle, host, port, ssl=ctx, origins=[None], compression=None,
                     server_header=None, max_size=32768, max_queue=8,
                     open_timeout=10, close_timeout=2, ping_interval=20, ping_timeout=15)
