"""What becomes of notes over time: leftovers, abandoned recordings, then old audio and notes."""

from __future__ import annotations

import shutil

from orberad.kernel.clock import parse

from orberad_voice_notes import ids
from orberad_voice_notes.store import NoteError, Store

DAY = 86400


def sweep_parts(store: Store, older_s: float) -> int:
    """Half written files older than `older_s`, and what a crash left of a deleted note."""
    removed = 0
    with store.locked():
        for doomed in store.root.glob(".del-*"):
            shutil.rmtree(doomed)
            removed += 1
        for part in store.root.glob("*/.*.part"):
            directory = part.parent
            if not ids.valid(directory.name) or directory.is_symlink():
                continue
            if store.clock.now() - part.lstat().st_mtime > older_s:
                part.unlink()
                removed += 1
    return removed


def abandoned(store: Store, after_s: float) -> tuple[list[str], list[str]]:
    finished: list[str] = []
    deleted: list[str] = []
    with store.locked():
        for note in store.ls(limit=None):
            if note["finished"] or store.clock.now() - parse(note["updated"]) <= after_s:
                continue
            if note["segments"]:
                store.finish(note["id"], swept=True)
                finished.append(note["id"])
            else:
                store.delete(note["id"])
                deleted.append(note["id"])
    return finished, deleted


def done(note: dict, *, bridge_on: bool) -> bool:
    """Nothing more is going to happen to it. Audio without a transcript is never done with."""
    if note["hold"] or any(s["state"] in ("failed", "queued") for s in note["segments"]):
        return False
    if note["state"] in ("organized", "handed-off"):
        return True
    return note["state"] == "transcribed" and not bridge_on


def gc(
    store: Store,
    *,
    now: float,
    keep_audio_days: float,
    keep_notes_days: float,
    bridge_on: bool,
    dry_run: bool = False,
) -> dict:
    """Apply the retention to every done note; 0 days means forever."""
    audio_removed: list[str] = []
    notes_removed: list[str] = []
    for listed in store.ls(limit=None):
        nid = listed["id"]
        with store.locked():
            try:
                note = store.get(nid)  # it may have changed since the listing
            except NoteError:
                continue
            if not done(note, bridge_on=bridge_on):
                continue
            age = now - parse(note["done_at"] or note["updated"])
            if keep_notes_days and age >= keep_notes_days * DAY:
                notes_removed.append(nid)
                if not dry_run:
                    store.delete(nid)
            elif keep_audio_days and not note["audio_gone"] and age >= keep_audio_days * DAY:
                audio_removed.append(nid)
                if not dry_run:
                    store.drop_audio(nid)
    return {"audio_removed": audio_removed, "notes_removed": notes_removed}
