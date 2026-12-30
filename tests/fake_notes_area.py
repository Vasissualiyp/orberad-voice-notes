"""The bridge area `notes` of a pretend assistant: it remembers notes by id in the fake's state
directory. `mark()` lets a test say what became of one."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

VERBS = {"ingest": {"write": True}, "ls": {"ttl": 0}}
FILE = "notes-area.json"


def load(state_dir: Path) -> dict[str, dict[str, Any]]:
    path = Path(state_dir) / FILE
    return json.loads(path.read_text()) if path.exists() else {}


def save(state_dir: Path, notes: dict[str, dict[str, Any]]) -> None:
    (Path(state_dir) / FILE).write_text(json.dumps(notes))


def mark(state_dir: Path, nid: str, state: str, error: str | None = None) -> None:
    notes = load(state_dir)
    notes[nid].update(state=state, error=error)
    save(state_dir, notes)


def handle(verb: str, request: dict, upload: bytes | None) -> dict:
    state_dir = Path(os.environ["ORBERAD_FAKE_BRIDGE_STATE"])
    notes, params = load(state_dir), request["params"]
    if verb == "ingest":
        nid, sha = params["id"], hashlib.sha256(params["markdown"].encode()).hexdigest()
        before = notes.get(nid)
        if before and before["sha"] == sha:
            answer = "unchanged"
        else:
            answer = "updated" if before else "queued"
            notes[nid] = {"sha": sha, "version": params["version"], "state": "queued"}
            notes[nid] |= {"error": None, "markdown": params["markdown"]}
            save(state_dir, notes)
        return {"ok": True, "note": {"id": nid, "state": answer, "version": params["version"]}}
    found = [
        {
            "id": nid,
            "state": notes[nid]["state"],
            "version": notes[nid]["version"],
            "organized": None,
            "error": notes[nid]["error"],
        }
        for nid in params["ids"]
        if nid in notes
    ]
    return {"ok": True, "notes": found, "as_of": datetime.now(UTC).isoformat()}
