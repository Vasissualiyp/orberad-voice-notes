"""Shared by all tests of the plugin: core's isolation, where the other plugins are, and helpers
for made-up notes. A fresh clone needs core (with its dev extra) and no PYTHONPATH."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _checkout(variable: str, name: str) -> Path | None:
    """The checkout the variable names, else the one beside this clone."""
    path = Path(os.environ.get(variable) or ROOT.parent / name).expanduser().resolve()
    return path if (path / "src").is_dir() else None


VOICE = _checkout("ORBERAD_VOICE", "orberad-voice")
BRIDGE = _checkout("ORBERAD_BRIDGE", "orberad-command-bridge")
NO_VOICE = (
    "These tests need the voice plugin: clone orberad-voice beside this clone, or set "
    "ORBERAD_VOICE."
)
NO_BRIDGE = (
    "Handoff tests need the command-bridge plugin: clone orberad-command-bridge beside this clone, "
    "or set ORBERAD_BRIDGE."
)
if VOICE is None:
    raise pytest.UsageError(NO_VOICE)

SOURCES = [str(tree / "src") for tree in (ROOT, VOICE, BRIDGE) if tree]
sys.path[:0] = [*SOURCES, str(ROOT / "tests")]
# for the processes the tests start; the isolation leaves this variable alone
os.environ["PYTHONPATH"] = os.pathsep.join(SOURCES)
# the isolation gives each test a HOME of its own; the browsers live under the real one
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache" / "ms-playwright"))

pytest_plugins = ["orberad.testing.isolation"]

from orberad.kernel.clock import FakeClock  # noqa: E402 - the path is set above

from orberad_voice_notes.limits import Limits  # noqa: E402 - the path is set above
from orberad_voice_notes.store import Store  # noqa: E402 - the path is set above


@pytest.fixture
def bridge_tree() -> Path:
    if BRIDGE is None:
        pytest.skip(NO_BRIDGE)
    return BRIDGE


def audio(head: bytes = b"\x1aE\xdf\xa3", size: int = 2000) -> bytes:
    """Bytes that pass the magic number check; not decodable."""
    return head + bytes(size - len(head))


def limits(**changes) -> Limits:
    values = {
        "max_bytes_total": 10**8,
        "min_free_bytes": 0,
        "max_notes": 2000,
        "max_open": 3,
        "seg_max_bytes": 10**6,
    }
    return Limits(**{**values, **changes})


def nid(number: int) -> str:
    return f"20301215-{number:06x}"


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def store(tmp_path, clock):
    return Store(tmp_path / "notes", clock=clock, limits=limits())


def make(store, number=1, *, texts=("the quick test sentence",), ms=1000, finish=True):
    """A note whose segments are transcribed; None is a failed one, "queue" stays queued."""
    note_id = nid(number)
    store.create(note_id)
    for n, _ in enumerate(texts, 1):
        store.add_segment(note_id, n, audio(), "audio/webm", ms)
    if finish:
        store.finish(note_id)
    for n, said in enumerate(texts, 1):
        if said is None:
            for _ in range(3):
                store.segment_done(note_id, n, error="cannot decode")
        elif said != "queue":
            store.segment_done(note_id, n, text=said)
    return store.get(note_id)
