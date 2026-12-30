from __future__ import annotations

import pytest

from conftest import make, nid
from orberad_voice_notes.retention import DAY, done, gc

QUEUED = [{"state": "queued"}]


@pytest.mark.parametrize(
    ("state", "segments", "with_bridge", "without"),
    [
        ("recording", QUEUED, False, False),
        ("transcribing", QUEUED, False, False),
        ("transcribed", [{"state": "ok"}], False, True),
        ("transcribed", [{"state": "ok"}, {"state": "skipped"}], False, True),
        ("transcribed", [{"state": "ok"}, {"state": "failed"}], False, False),
        ("handed-off", [{"state": "ok"}], True, True),
        ("handed-off", [{"state": "failed"}], False, False),
        ("organized", [{"state": "ok"}], True, True),
        ("failed", [{"state": "failed"}], False, False),
        ("failed", [{"state": "skipped"}], False, False),
    ],
)
def test_done(state, segments, with_bridge, without):
    note = {"state": state, "segments": segments, "hold": False}
    assert done(note, bridge_on=True) is with_bridge
    assert done(note, bridge_on=False) is without
    assert done({**note, "hold": True}, bridge_on=False) is False


def run(store, clock, **changes):
    options = {"keep_audio_days": 30, "keep_notes_days": 0, "bridge_on": False, **changes}
    return gc(store, now=clock.now(), **options)


def test_gc_removes_audio_and_keeps_the_texts(store, clock):
    note = make(store, 1)
    store.edit(nid(1), "mine", note["rev"])
    make(store, 2)
    store.meta(nid(2), hold=True)
    make(store, 3, texts=("a", None))
    clock.advance(29 * DAY)
    assert run(store, clock) == {"audio_removed": [], "notes_removed": []}
    clock.advance(DAY)
    assert run(store, clock, keep_audio_days=0)["audio_removed"] == []
    assert run(store, clock, bridge_on=True)["audio_removed"] == []
    assert run(store, clock, dry_run=True)["audio_removed"] == [nid(1)]
    assert (store.root / nid(1) / "seg-0001.webm").exists()
    assert run(store, clock)["audio_removed"] == [nid(1)]
    left = {p.name for p in (store.root / nid(1)).iterdir() if not p.name.startswith(".")}
    assert left == {"note.json", "transcript.md", "edited.md", "seg-0001.txt"}
    assert store.get(nid(1))["audio_gone"] is True
    assert run(store, clock)["audio_removed"] == []


def test_the_time_starts_at_handoff_and_at_release(store, clock):
    make(store, 1)
    make(store, 2)
    store.meta(nid(2), hold=True)
    clock.advance(40 * DAY)
    store.handed_off(nid(1), ref="", sha="", version=1)
    store.meta(nid(2), hold=False)
    assert run(store, clock)["audio_removed"] == []
    clock.advance(30 * DAY)
    assert sorted(run(store, clock)["audio_removed"]) == [nid(1), nid(2)]


def test_old_notes_are_removed_only_when_asked(store, clock):
    make(store, 1)
    make(store, 2)
    store.meta(nid(2), hold=True)
    clock.advance(100 * DAY)
    assert run(store, clock, keep_notes_days=90, dry_run=True)["notes_removed"] == [nid(1)]
    assert run(store, clock, keep_notes_days=90)["notes_removed"] == [nid(1)]
    assert [n["id"] for n in store.ls()] == [nid(2)]
