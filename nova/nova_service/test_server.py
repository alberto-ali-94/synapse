"""Loopback WSS contract tests. Ephemeral keys, no cloud requests, no live archive."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from .auth import Challenge, Locked, Pairing, PREFIX, encode
from .server import Service


class Probe:
    def __init__(self):
        self.opened = self.closed = 0
        self.texts = []

    def session(self):
        self.opened += 1
        return self

    def close(self):
        self.closed += 1

    def discard_pending(self):
        self.discarded = True

    def turn(self, text, chunks, emit, check):
        if text is None:
            self.samples = b''.join(chunks)
            emit(dict(type='transcript', text='voce'))
        check()
        self.texts.append(text)
        emit(dict(type='reply', text='Ciao'))
        if text is None:
            emit(b'\x00\x01')


def tls(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'localhost')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
            .sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    crt, priv = folder / 'cert.pem', folder / 'test.key'
    crt.write_bytes(cert.public_bytes(pem))
    priv.write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return crt, priv


class PrivateFiles(unittest.TestCase):
    def test_owner_only(self):
        from .__main__ import check_private
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config'
            path.touch(mode=0o600)
            check_private(path)
            check_private(Path(folder), directory=True)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                check_private(path)


class Contract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.pairing = Pairing(home / 'pair')
        self.key = ec.generate_private_key(ec.SECP256R1())
        raw = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.params = encode(raw), hashlib.sha256(raw).hexdigest()
        self.pairing.enroll(*self.params)
        self.probe = Probe()
        self.service = Service(self.pairing, self.probe)
        cert, key = tls(home)
        self.ctx = ssl.create_default_context(cafile=str(cert))
        server = await self.enterAsyncContext(self.service.listen('127.0.0.1', 0, cert, key))
        port = server.sockets[0].getsockname()[1]
        self.url = f'wss://127.0.0.1:{port}/v1/session'

    async def challenge(self, key=None):
        import base64
        ws = await self.enterAsyncContext(connect(self.url, ssl=self.ctx, proxy=None))
        data = json.loads(await ws.recv())
        self.assertEqual(data['type'], 'challenge')
        sig = (key or self.key).sign(PREFIX + base64.b64decode(data['nonce']), ec.ECDSA(hashes.SHA256()))
        return ws, json.dumps(dict(type='unlock', signature=encode(sig)))

    async def unlock(self):
        ws, proof = await self.challenge()
        await ws.send(proof)
        self.assertEqual(json.loads(await ws.recv())['profile'], 'alberto')
        return ws

    async def denied(self, ws):
        with self.assertRaises(ConnectionClosed):
            await asyncio.wait_for(ws.recv(), 3)

    async def test_key_hint_and_tls(self):
        import base64
        ws, _ = await self.challenge()
        self.assertEqual(ws.transport.get_extra_info("ssl_object").version(), "TLSv1.3")
        async with connect(self.url, ssl=self.ctx, proxy=None) as other:
            frame = json.loads(await other.recv())
            nonce = base64.b64decode(frame['nonce'])
            pub = base64.b64decode(self.params[0])
            self.assertEqual(frame['key_hint'], encode(hashlib.sha256(nonce + pub).digest()))

    async def test_wrong_tls_name_rejected(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            async with connect(self.url, ssl=self.ctx, server_hostname='wrong.invalid', proxy=None):
                self.fail('unexpected TLS connection')

    async def test_internal_error_is_not_a_lock(self):
        ws = await self.unlock()
        with patch.object(self.probe, 'turn', side_effect=RuntimeError('sensitive')), \
                self.assertLogs('nova.mobile', level='ERROR') as logs:
            await ws.send('{"type":"text","seq":1,"text":"private"}')
            await self.denied(ws)
        self.assertEqual(ws.close_code, 1011)
        self.assertNotIn('sensitive', str(logs.output))
        self.assertNotIn('private', str(logs.output))

    async def test_two_text_turns(self):
        with self.assertLogs('nova.mobile', level=35) as logs:
            ws = await self.unlock()
            for seq in (1, 2):
                await ws.send(json.dumps(dict(type='text', seq=seq, text='messaggio privato')))
                self.assertEqual(json.loads(await ws.recv()), dict(type='reply', seq=seq, text='Ciao'))
                self.assertEqual(json.loads(await ws.recv()), dict(type='done', seq=seq))
        self.assertNotIn('messaggio privato', str(logs.output))
        self.assertNotIn('Ciao', str(logs.output))

    async def test_no_trust_in_client_profile(self):
        ws, _ = await self.challenge()
        await ws.send('{"type":"unlock","profile":"alberto","faceId":true}')
        await self.denied(ws)
        self.assertEqual(self.probe.opened, 0)

    async def test_wrong_device_and_replay(self):
        ws, wrong = await self.challenge(ec.generate_private_key(ec.SECP256R1()))
        await ws.send(wrong)
        await self.denied(ws)
        a, proof = await self.challenge()
        b, _ = await self.challenge()
        await b.send(proof)
        await self.denied(b)
        self.assertFalse(self.probe.opened)
        await a.send(proof)
        self.assertEqual(json.loads(await a.recv())['type'], 'ready')
        await a.send(proof)
        await self.denied(a)

    async def test_revocation_and_expiry(self):
        with self.assertRaises(FileExistsError):
            self.pairing.enroll(*self.params)
        challenge = Challenge(self.pairing)
        challenge.deadline = 0
        with self.assertRaises(Locked):
            challenge.verify('AA==')
        ws = await self.unlock()
        self.pairing.revoke()
        self.pairing.enroll(*self.params)
        await ws.send('{"type":"text","seq":1,"text":"ciao"}')
        await self.denied(ws)
        self.assertEqual(self.probe.texts, [])

    async def test_text_audio_lock(self):
        ws = await self.unlock()
        await ws.send('{"type":"text","seq":1,"text":"ciao"}')
        self.assertEqual(json.loads(await ws.recv())['type'], 'reply')
        self.assertEqual(json.loads(await ws.recv()), {'type':'done','seq':1})
        await ws.send('{"type":"voice.start","seq":2}')
        await ws.send(b'\x01\x02'*800)
        await ws.send('{"type":"voice.end"}')
        self.assertEqual(json.loads(await ws.recv())['type'],'transcript')
        self.assertEqual(json.loads(await ws.recv())['type'],'reply')
        self.assertEqual(await ws.recv(), b'\x00\x01')
        self.assertEqual(json.loads(await ws.recv()), {'type':'done','seq':2})
        self.assertEqual(len(self.probe.samples),1600)
        await ws.send('{"type":"lock"}')
        await self.denied(ws)

    async def test_voice_cancel_preserves_session_and_discards_partial_speech(self):
        ws = await self.unlock()
        for seq in (1, 2):
            await ws.send(json.dumps(dict(type='voice.start', seq=seq)))
            if seq == 2:
                await ws.send(bytes(1600))
            await ws.send('{"type":"voice.cancel"}')
            self.assertEqual(json.loads(await ws.recv()), dict(type='error', code='cancelled', seq=seq))
            self.assertEqual(json.loads(await ws.recv()), dict(type='done', seq=seq))
        self.assertEqual(self.probe.texts, [])
        await ws.send('{"type":"text","seq":3,"text":"ciao"}')
        self.assertEqual(json.loads(await ws.recv())['type'], 'reply')
        self.assertEqual(json.loads(await ws.recv()), dict(type='done', seq=3))

    async def test_one_session_and_ordered_turns(self):
        ws = await self.unlock()
        other, proof = await self.challenge()
        await other.send(proof)
        await self.denied(other)
        await ws.send('{"type":"text","seq":2,"text":"ciao"}')
        await self.denied(ws)
        self.assertEqual(self.probe.texts, [])

    async def test_odd_audio_rejected(self):
        ws = await self.unlock()
        await ws.send('{"type":"voice.start","seq":1}')
        await ws.send(b'X')
        await self.denied(ws)
        self.assertEqual(self.probe.texts, [])

    async def test_disconnect_prevents_late_write(self):
        started, stopped = threading.Event(), threading.Event()
        def work(text, chunks, emit, check):
            started.set()
            try:
                import time
                for _ in range(100):
                    time.sleep(.01)
                    check()
                self.probe.texts.append('late')
            finally:
                stopped.set()
        self.probe.turn = work
        ws = await self.unlock()
        await ws.send('{"type":"text","seq":1,"text":"ciao"}')
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        await ws.close()
        self.assertTrue(await asyncio.to_thread(stopped.wait, 2))
        self.assertFalse(self.probe.texts)

    async def test_commit_finishes_even_if_stop_crosses_reply(self):
        def commit(text, chunks, emit, check):
            check(commit=True)
            emit(dict(type='reply', text='Confermato'))

        ws = await self.unlock()
        with patch.object(self.probe, 'turn', commit):
            await ws.send(json.dumps(dict(type='text', seq=1, text='confermo')))
            self.assertEqual(json.loads(await ws.recv())['type'], 'reply')
            await ws.send(json.dumps(dict(type='turn.cancel', seq=1)))
            self.assertEqual(json.loads(await ws.recv())['type'], 'done')
        await ws.send(json.dumps(dict(type='text', seq=2, text='ciao')))
        self.assertEqual(json.loads(await ws.recv())['type'], 'reply')
        self.assertEqual(json.loads(await ws.recv()), dict(type='done', seq=2))

    async def test_cancel_stream_and_continue(self):
        def streaming(text, chunks, emit, check):
            import time
            emit(dict(type='delta', text='Inizio'))
            for _ in range(200):
                time.sleep(.01)
                check()
            self.fail('Cancellation was ignored')

        ws = await self.unlock()
        with patch.object(self.probe, 'turn', streaming):
            await ws.send(json.dumps(dict(type='text', seq=1, text='ciao')))
            self.assertEqual(json.loads(await ws.recv())['type'], 'delta')
            await ws.send(json.dumps(dict(type='turn.cancel', seq=1)))
            self.assertEqual(json.loads(await ws.recv())['code'], 'cancelled')
            self.assertEqual(json.loads(await ws.recv())['type'], 'done')
        self.assertTrue(self.probe.discarded)
        await ws.send(json.dumps(dict(type='text', seq=2, text='secondo')))
        self.assertEqual(json.loads(await ws.recv())['type'], 'reply')
        self.assertEqual(json.loads(await ws.recv()), dict(type='done', seq=2))

    async def test_idle_deadline(self):
        with patch('nova_service.server.IDLE_SECONDS', .1):
            ws = await self.unlock()
            await self.denied(ws)

    async def test_web_origin_refused(self):
        with self.assertRaises(InvalidStatus):
            async with connect(self.url, ssl=self.ctx, origin='https://example.com', proxy=None):
                self.fail('unexpected browser connection')

    async def test_real_engine_with_temporary_archive(self):
        """Use cached E5 when explicitly enabled. No microphone or cloud credentials."""
        import os
        if os.environ.get('NOVA_TEST_E5') != '1':
            self.skipTest('Set NOVA_TEST_E5=1 with the E5 model already cached.')
        from .engine import Runtime, LunaBackend
        from unittest.mock import MagicMock
        import numpy as np

        def request(client, payload, key, check, label, on_text=None):
            check()
            if label == 'estrazione ricordi':
                content = json.dumps(dict(memories=[dict(text='Alberto vive a Torino.', evidence='Torino',
                                    type='fact', domain='personal', conflict=None, valid_until=None)]))
            else:
                self.assertIn('Alberto vive a Torino.', payload['instructions'])
                self.assertIn('"channel":"mobile"', payload['instructions'])
                content = 'Torino.'
                on_text(content)
            return dict(id='resp_test', status='completed', _nova_streamed_text=content, output=[
                dict(type='message', role='assistant', content=[dict(type='output_text',text=content)])])

        with patch('nova_service.engine.load_key',return_value='offline'), \
             patch('nova_core.conversation.gpt_backend.load_key',return_value='offline'), \
             patch.object(LunaBackend,'_request',request):
            runtime = await asyncio.to_thread(Runtime, self.pairing.path.parent / 'memory')
            self.addCleanup(runtime.close)
            self.service.runtime = runtime
            runtime.classifier.classify = lambda *a, **k: dict(write='none')
            ws = await self.unlock()

            async def ask(seq, text):
                await ws.send(json.dumps(dict(type='text',seq=seq,text=text)))
                events = []
                while True:
                    event = json.loads(await ws.recv())
                    if event['type'] == 'done':
                        return events
                    events.append(event)

            await ask(1, 'Ricordati che vivo a Torino.')
            self.assertEqual(runtime.store.count(),1)
            events = await ask(2, 'Dove vivo?')
            self.assertEqual([x['type'] for x in events],['delta','reply'])
            self.assertEqual(events[-1]['text'],'Torino.')
            self.assertTrue(events[-1]['regenerable'])
            await ws.send(json.dumps(dict(type='regenerate', seq=3)))
            for name in ('delta', 'reply', 'done'):
                self.assertEqual(json.loads(await ws.recv())['type'], name)
            self.assertEqual(runtime.store.count(), 1)
            runtime.transcriber = MagicMock()
            stt = runtime.transcriber.session.return_value.__enter__.return_value
            stt.finish.return_value = 'Dove vivo?'
            runtime.voice = MagicMock()
            runtime.voice.stream.side_effect = lambda _, voice: (x for x in [np.array([2,3],dtype='<i2')])
            await ws.send('{"type":"voice.start","seq":4,"voice":"Charon"}')
            await ws.send(bytes(1600))
            await ws.send('{"type":"voice.end"}')
            for name in ('transcript','delta','reply'):
                self.assertEqual(json.loads(await ws.recv())['type'],name)
            self.assertEqual(await ws.recv(),b'\x02\x00\x03\x00')
            self.assertEqual(json.loads(await ws.recv())['type'],'done')
            self.assertEqual(stt.send.call_count,1)
            self.assertEqual(runtime.voice.stream.call_args.kwargs['voice'], 'Charon')
            await ask(5,'Elimina il ricordo su Torino')
            self.assertEqual(runtime.store.count(),1)
            events = await ask(6,'Confermo la cancellazione di questo ricordo')
            self.assertEqual(events[0]['type'],'history.cleared')
            self.assertEqual(runtime.store.count(),0)
            await ws.close()
