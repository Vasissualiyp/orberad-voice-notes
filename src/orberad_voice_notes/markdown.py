"""A note as one Markdown document: what is exported and what is handed over."""

from __future__ import annotations

import hashlib
import json
import re

# Line breaks and controls that JSON leaves as they are but a front matter reader may not.
_UNSAFE = re.compile("[\x7f-\x9f  ]")


def _quoted(value: str) -> str:
    dumped = json.dumps(value, ensure_ascii=False)
    return _UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", dumped)


def raw(note: dict, text: str, version: int) -> str:
    segments = note["segments"]
    fields = {
        "source": "orberad-voice-notes",
        "note_id": note["id"],
        "kind": note["kind"],
        "title": _quoted(note["title"]),
        "topic": _quoted(note["topic"]),
        "recorded": _quoted(note["created"]),
        "duration_s": round(sum(s["ms"] for s in segments) / 1000),
        "segments": len(segments),
        "segments_skipped": sum(s["state"] == "skipped" for s in segments),
        "edited": "true" if note.get("edited") else "false",
        "language": _quoted(note["language"]),
        "version": version,
    }
    head = "".join(f"{key}: {value}\n" for key, value in fields.items())
    body = text.rstrip("\n")
    return f"---\n{head}---\n\n{body}\n" if body else f"---\n{head}---\n"


def sha(markdown: str) -> str:
    return hashlib.sha256(markdown.encode("utf-8", "replace")).hexdigest()
