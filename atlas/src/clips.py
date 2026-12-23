"""Local POSIX archive. Publication uses a no-replace hard link on the same volume."""
import fcntl
import hashlib
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

MAX_CLIP = 32 * 1024 * 1024
EVENT_ID = re.compile(r"evt-[0-9]+")
STAGE = re.compile(r"\.atlas-[a-zA-Z0-9_-]+\.part")


class ClipTooLarge(ValueError):
    pass


class EmptyClip(ValueError):
    pass


class ArchiveError(RuntimeError):
    pass


@contextmanager
def archive_lock(archive, *, wait=True):
    fd = os.open(archive, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield
    finally:
        os.close(fd)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def digest(stream, destination=None):
    sha = hashlib.sha256()
    size = 0
    while chunk := stream.read(65536):
        size += len(chunk)
        if destination is not None:
            if size > MAX_CLIP:
                raise ClipTooLarge(f"Clip exceeds the limit of {MAX_CLIP} bytes")
            destination.write(chunk)
        sha.update(chunk)
    if not size:
        raise EmptyClip("Clip is empty")
    return size, sha.hexdigest()


def inspect_clip(path):
    if path.is_symlink() or not path.is_file():
        raise ArchiveError("Missing or unsafe clip")
    with path.open("rb") as stream:
        return digest(stream)


@contextmanager
def staged(archive, stream):
    # Register the live file lock before a concurrent startup sweep can see it.
    with archive_lock(archive):
        out = tempfile.NamedTemporaryFile(dir=archive, prefix=".atlas-", suffix=".part", delete=False)
        path = Path(out.name)
        try:
            fcntl.flock(out, fcntl.LOCK_EX)
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise
    with out:
        try:
            size, sha = digest(stream, out)
            out.flush()
            os.fsync(out.fileno())
            sync_dir(archive)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        # The repository now owns cleanup. A committed intent must survive exceptions.
        yield path, size, sha


def publish(stage, target):
    if target.parent.is_symlink():
        raise ArchiveError("Unsafe event directory")
    target.parent.mkdir(mode=0o700, exist_ok=True)
    os.link(stage, target)
    sync_dir(target.parent)
    sync_dir(target.parent.parent)


def sweep(archive, protected):
    for path in archive.glob(".atlas-*.part"):
        if not STAGE.fullmatch(path.name) or path.name in protected or path.is_symlink():
            continue
        with path.open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            path.unlink()
