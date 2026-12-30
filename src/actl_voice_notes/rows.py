"""A note as it starts, and as lists, the page and the command line show it."""

from __future__ import annotations

SEGMENT_STATES = ("ok", "queued", "failed", "skipped")
COPIED = ("id", "kind", "title", "topic", "created", "updated", "state", "finished", "hold")


def derive(note: dict) -> str:
    """The state follows from the segments and what became of the note."""
    states = [s["state"] for s in note["segments"]]
    if not note["finished"]:
        return "recording"
    if "queued" in states:
        return "transcribing"
    if "ok" not in states:
        return "failed"
    if (note.get("remote") or {}).get("state") == "organized":
        return "organized"
    return "handed-off" if note.get("handoff") else "transcribed"


def takes_segments(note: dict) -> bool:
    """Open notes, and notes that only the sweep of abandoned notes finished: the device that
    records one may have been offline or paused for a day, and its later parts must not be lost."""
    if not note["finished"]:
        return True
    return bool(note.get("swept")) and not note["audio_gone"]


def new_note(nid: str, kind: str, now: str) -> dict:
    """The record of a recording that has just begun."""
    return {
        "id": nid, "kind": kind, "title": "", "topic": "", "created": now, "updated": now,
        "finished": False, "hold": False, "state": "recording", "segments": [],
        "chars": 0, "error": "", "language": "", "handoff": None, "handoff_error": None,
        "hv": 0, "remote": None, "done_at": None, "audio_gone": False, "swept": False,
    }  # fmt: skip


def row(note: dict, *, edited: bool) -> dict:
    segments = note["segments"]
    counts = {state: sum(s["state"] == state for s in segments) for state in SEGMENT_STATES}
    return {
        **{key: note[key] for key in COPIED},
        "segments": len(segments),
        **counts,
        "ms": sum(s["ms"] for s in segments),
        "bytes": sum(s["bytes"] for s in segments),
        "chars": note["chars"],
        "edited": edited,
        "error": note["error"],
        "handoff": note["handoff"],
        "handoff_error": note["handoff_error"],
        "remote": note["remote"],
        "audio": not note["audio_gone"],
        "rev": note["rev"],
    }


def segments_view(note: dict) -> list[dict]:
    keys = ("n", "ms", "bytes", "state", "tries", "error")
    return [{key: seg[key] for key in keys} for seg in note["segments"]]
