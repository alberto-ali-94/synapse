"""Local administration and service entry point."""
import argparse
import asyncio
import os
import logging
import signal
import stat
from pathlib import Path
from nova_core.paths import ROOT_DIR
from .auth import Locked, Pairing

HOME = ROOT_DIR / '.private' / 'mobile'


def check_private(path, *, directory=False):
    info = path.lstat()
    correct_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not correct_type(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        mode = '700' if directory else '600'
        raise ValueError(f'{path}: use a private path owned by this account (mode {mode})')


async def run(options, pairing):
    from nova_core.console import configure_console
    from .engine import Runtime
    from .server import Service
    configure_console(options.verbose)
    # Transport diagnostics may include frames. NovaLink logs only stage names and counters.
    logging.getLogger('websockets.server').setLevel(logging.CRITICAL)
    logging.getLogger('websockets.protocol').setLevel(logging.CRITICAL)
    pairing.current()
    check_private(pairing.path)
    check_private(Path(options.key))
    config = ROOT_DIR / 'config.toml'
    if config.exists():
        check_private(config)
    archive = HOME / 'memory'
    archive.mkdir(mode=0o700, exist_ok=True)
    check_private(archive, directory=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    runtime = Runtime(archive)
    try:
        async with Service(pairing, runtime).listen(options.host, options.port, options.cert, options.key):
            print(f'Nova mobile ready on {options.host}:{options.port} (WSS)', flush=True)
            await stop.wait()
    finally:
        runtime.close()


def main():
    parser = argparse.ArgumentParser(description='Nova mobile backend')
    commands = parser.add_subparsers(dest='command', required=True)
    enroll = commands.add_parser('pair', help='Trust one device public key locally')
    enroll.add_argument('--public-key', required=True)
    enroll.add_argument('--fingerprint', required=True)
    commands.add_parser('revoke', help='Invalidate the current device and session')
    start = commands.add_parser('serve', help='Start the TLS-only WebSocket server')
    start.add_argument('--cert', required=True)
    start.add_argument('--key', required=True)
    start.add_argument('--host', default='127.0.0.1')
    start.add_argument('--port', type=int, default=8765)
    start.add_argument('--verbose', action='store_true')
    options = parser.parse_args()
    os.umask(0o077)
    pairing = Pairing(HOME / 'device')
    try:
        if options.command == 'pair':
            pairing.enroll(options.public_key, options.fingerprint)
            print('Device paired with Alberto.')
        elif options.command == 'revoke':
            pairing.revoke()
            print('Pairing revoked.')
        else:
            asyncio.run(run(options, pairing))
    except Locked:
        parser.error('Pair a device locally before starting the service.')
    except FileExistsError:
        parser.error('A device is already paired. Revoke it before pairing another.')
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
