"""What a segment is, told from its first bytes, and how a note's files are read and written."""

from __future__ import annotations

import os
import re
import secrets
import stat
from collections.abc import Callable
from pathlib import Path

MIN_BYTES = 1000
_SEGMENT = re.compile(r"seg-\d{4}\.(webm|ogg|m4a|wav|mp3|flac)")
EXT = {"webm": "webm", "ogg": "ogg", "mp4": "m4a", "wav": "wav", "mp3": "mp3", "flac": "flac"}
MIME = {
    "webm": "audio/webm",
    "ogg": "audio/ogg",
    "m4a": "audio/mp4",
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
}


def sniff(data: bytes) -> str | None:
    """The container by its magic number, whatever the client called it."""
    if data[:4] == b"\x1aE\xdf\xa3":
        return "webm"
    if data[:4] == b"OggS":
        return "ogg"
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "mp4"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:4] == b"fLaC":
        return "flac"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    return None


def write_atomic(path: Path, data: bytes) -> None:
    """Temporary file, fsync, rename; 0600. A link at `path` is replaced, not followed."""
    tmp = path.with_name(f".{path.stem}.{secrets.token_hex(4)}.part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_capped(path: Path, max_bytes: int | None) -> bytes:
    """A regular file, not a link; OverflowError when it holds more than `max_bytes`."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        if max_bytes is None:
            return handle.read()
        if info.st_size > max_bytes:
            raise OverflowError
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise OverflowError
    return data


def read_text(path: Path) -> str | None:
    """A text file of a note; None when it is missing or not a plain file."""
    try:
        return read_capped(path, None).decode("utf-8", "replace")
    except OSError:
        return None


def remove_segments(directory: Path) -> None:
    """All segment audio, also what a crash left out of the record."""
    for path in directory.iterdir():
        if _SEGMENT.fullmatch(path.name):
            path.unlink(missing_ok=True)


def add_late(edited: Path, seg: dict, text: str, *, save: Callable[[], object]) -> None:
    """The text of a late part goes under the corrected transcript, if there still is one. Its place
    is saved first: a second try after a failed write replaces the paragraph instead of adding one
    (nobody can edit while a part is queued)."""
    old, said = read_text(edited), " ".join(text.split())
    if seg["late"] is True:
        seg["late"] = len(old or "")
        save()
    after = seg.pop("late")
    if old is not None:
        both = "\n\n".join(part for part in (old[:after].rstrip(), said) if part)
        write_atomic(edited, both.encode("utf-8", "replace"))
