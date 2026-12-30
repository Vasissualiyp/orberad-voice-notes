"""Handing notes over to the assistant program. Only this module knows the command bridge."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from agentctl_core.kernel.clock import Clock

from actl_voice_notes import markdown

State = Literal["off", "unconfigured", "unsupported", "on"]
#: The bridge's `context_source`, the same in every call.
SOURCE = "voice-notes"
#: Seconds before the automatic handoff tries a note again, by the kind of its last error.
RETRY_S = {
    "usage": 6 * 3600,
    "forbidden": 6 * 3600,
    "not_found": 6 * 3600,
    "lock": 5 * 60,
    "upstream": 15 * 60,
    "unavailable": 15 * 60,
}
#: Kinds that say the program cannot take anything just now.
TRY_LATER = frozenset({"lock", "upstream", "unavailable"})
_ROUTE_STATUS = {
    "not_configured": 404,
    "unsupported": 404,
    "usage": 502,
    "forbidden": 502,
    "not_found": 502,
}


class HandoffError(Exception):
    """A refusal or failure of the bridge; `kind` is one of the contract's error kinds."""

    def __init__(self, kind: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.kind, self.message, self.retry_after = kind, message, retry_after

    @property
    def status(self) -> int:
        """The HTTP status a route answers with."""
        return _ROUTE_STATUS.get(self.kind, 503)


def document(note: dict[str, Any], text: str) -> tuple[int, str]:
    """(version, Markdown) of the next handoff. Unchanged content keeps its version."""
    last = note.get("handoff")
    if last:
        same = markdown.raw(note, text, last["version"])
        if markdown.sha(same) == last["sha"]:
            return last["version"], same
    version = int(note.get("hv") or 0) + 1
    return version, markdown.raw(note, text, version)


class Handoff:
    def __init__(self, client: Any | None, *, clock: Clock) -> None:
        self._client = client
        self._clock = clock

    def state(self) -> State:
        if self._client is None:
            return "off"
        if not self._client.status()["configured"]:
            return "unconfigured"
        return "on" if self._client.supports("notes.ingest") else "unsupported"

    def receives(self) -> bool:
        """Whether notes are meant to go to a program, also while it cannot be asked.

        Retention uses this: an outage of the program must not make audio look finished with.
        """
        state = self.state()
        if state == "unsupported":
            return not self._client.status()["ok"]  # type: ignore[union-attr]
        return state == "on"

    def can_poll(self) -> bool:
        return self.state() == "on" and self._client.supports("notes.ls")  # type: ignore[union-attr]

    def ingest(self, note: dict[str, Any], text: str, *, now: bool) -> dict[str, Any]:
        version, body = document(note, text)
        params = {"id": note["id"], "markdown": body, "version": version, "now": now}
        answer = self._call("notes.ingest", params, write=True)
        found = answer.get("note")
        if not isinstance(found, dict):
            raise HandoffError("upstream", "bad answer from the assistant")
        return found

    def poll(self, ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not self.can_poll():
            return {}
        answer = self._call("notes.ls", {"ids": list(ids)}, ttl=0)
        rows = answer.get("notes")
        if not isinstance(rows, list):
            raise HandoffError("upstream", "bad answer from the assistant")
        return {
            row["id"]: {k: row.get(k) for k in ("state", "version", "organized", "error")}
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        }

    def _call(self, verb: str, params: dict[str, Any], **options: Any) -> dict[str, Any]:
        client = self._client
        if client is None:
            raise HandoffError("not_configured", "no assistant is connected")
        try:
            return client.call(verb, params, context_source=SOURCE, **options)
        except client.Error as error:
            raise HandoffError(error.kind, error.message, error.retry_after) from error


def deliver(store: Any, handoff: Handoff, nid: str, *, now: bool) -> dict[str, Any]:
    """Send one note and record the outcome on it; returns the stored note."""
    note = store.get(nid)
    text = store.transcript(nid)
    version, body = document(note, text)
    try:
        handoff.ingest(note, text, now=now)
    except HandoffError as error:
        if error.kind not in ("not_configured", "unsupported"):
            store.handoff_failed(nid, error.kind, error.message)
        raise
    with store.locked():
        current = store.get(nid)
        if current["rev"] != note["rev"]:
            return current  # changed during the call: it is still to be handed over
        return store.handed_off(nid, ref="", sha=markdown.sha(body), version=version)
