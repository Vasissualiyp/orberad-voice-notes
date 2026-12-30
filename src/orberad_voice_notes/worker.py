"""The background worker: transcribes queued segments, then keeps the store in order."""

from __future__ import annotations

import logging
import threading
from typing import Any

from orberad.kernel.clock import iso, parse

from orberad_voice_notes import retention, schema
from orberad_voice_notes.handoff import RETRY_S, TRY_LATER, HandoffError, deliver
from orberad_voice_notes.store import NoteError

TRANSIENT = {"busy", "down", "unreachable", "timeout", "bad_answer"}
#: Faults of the account or the configuration, not of a recording: all transcription pauses.
FAULTS = {"quota", "refused", "model"}
PAUSE_S = 10 * 60
OFF_BACKOFF_S = 60
IDLE_WAIT_S = 5.0
STOP_SLICE_S = 0.2
HOUSEKEEPING_S = 60
GC_S = 86400
POLL_S = 30 * 60
AUTO_PER_PASS = 5
POLL_IDS = 200
_log = logging.getLogger("orberad.voice-notes")


class TranscribeWorker:
    def __init__(self, runtime: Any, *, state: Any) -> None:
        self._runtime = runtime
        self._state = state  # JsonStore: backoff_until, last_gc, last_poll
        self._backoff = 0
        self._last = "idle"
        self._error = ""
        self._kick = threading.Event()
        self._tidied: float | None = None
        self._retry_at: dict[str, float] = {}

    def step(self) -> str:
        self._last = self._step()
        return self._last

    def _step(self) -> str:
        runtime = self._runtime
        now = runtime.clock.now()
        if parse(self._state.read().get("backoff_until")) > now:
            return "backoff"
        stt = runtime.stt
        if not stt.available() and not stt.status().configured:
            return self._off()
        found = runtime.store.next_segment()
        if found is None:
            return "idle"
        nid, seg = found
        return self._transcribe(nid, seg)

    def _transcribe(self, nid: str, seg: dict[str, Any]) -> str:
        from orberad_voice.errors import VoiceError  # the plugin must import without voice

        runtime = self._runtime
        try:
            data = runtime.store.read_segment(nid, seg, runtime.stt.status().max_bytes)
            done = runtime.stt.transcribe(
                data,
                mime=seg["mime"],
                ms=seg["ms"],
                priority="background",
                wait_s=2.0,
            )
        except VoiceError as error:
            if error.code == "off":
                return self._off()
            if error.code in FAULTS:
                return self._pause(error.message)
            if error.code in TRANSIENT:
                return self._wait_longer(error.message)
            _log.warning("segment refused: %s", error.code)
            return self._record(nid, seg["n"], error=error.message)
        except NoteError as error:
            _log.warning("segment unreadable: %s", error.code)
            return self._record(nid, seg["n"], error=error.message)
        except Exception as error:
            _log.warning("transcription failed: %s", type(error).__name__)
            return self._record(nid, seg["n"], error="transcription failed")
        self._backoff, self._error = 0, ""
        if self._state.read().get("paused"):
            self._state.update(lambda data: {**data, "paused": ""})
        return self._record(nid, seg["n"], text=done.text)

    def _record(self, nid: str, n: int, **outcome: str) -> str:
        try:
            self._runtime.store.segment_done(nid, n, **outcome)
        except NoteError as error:
            if error.code != "not_found":  # deleted meanwhile
                raise
            return "done"
        self._error = outcome.get("error", "")
        self._runtime.publish()
        return "error" if "error" in outcome else "done"

    def _off(self) -> str:
        self._hold(OFF_BACKOFF_S)
        return "off"

    def _wait_longer(self, message: str) -> str:
        self._backoff = min(300, max(5, 2 * self._backoff))
        self._error = message
        self._hold(self._backoff)
        self._last = "backoff"
        self._runtime.publish()
        return "backoff"

    def _pause(self, message: str) -> str:
        """The segment stays queued and no try is counted: no recording is lost by it."""
        _log.warning("transcription paused")
        self._error = message
        self._hold(PAUSE_S, paused=message)
        self._last = "backoff"
        self._runtime.publish()
        return "backoff"

    def try_now(self) -> None:
        """The owner says the account or setting is in order again: wait no longer."""
        self._backoff, self._error = 0, ""
        self._state.update(lambda data: {**data, "backoff_until": None, "paused": ""})
        self._runtime.publish()
        self.kick()

    def _hold(self, seconds: int, *, paused: str = "") -> None:
        until = iso(self._runtime.clock.now() + seconds)
        self._state.update(lambda data: {**data, "backoff_until": until, "paused": paused})

    def status(self) -> dict[str, Any]:
        state = self._state.read()
        until = parse(state.get("backoff_until"))
        notes = self._runtime.store.ls(limit=None)
        queued = sum(1 for n in notes for s in n["segments"] if s["state"] == "queued")
        return {
            "state": self._last,
            "queued": queued,
            "backoff_s": max(0, round(until - self._runtime.clock.now())),
            "error": self._error,
            # the fault's sentence while the pause lasts, else ""
            "paused": state.get("paused", "") if until > self._runtime.clock.now() else "",
        }

    # --- housekeeping ----------------------------------------------------------------

    def housekeeping(self) -> None:
        """Due once a minute: stale uploads, abandoned notes, retention and the handoff."""
        now = self._runtime.clock.now()
        if self._tidied is not None and 0 <= now - self._tidied < HOUSEKEEPING_S:
            return
        self._tidied = now
        for task in (self._sweep, self._collect, self._auto_handoff, self._poll):
            try:
                task(now)
            except Exception as error:
                _log.warning("housekeeping %s: %s", task.__name__, type(error).__name__)

    def _sweep(self, now: float) -> None:
        store = self._runtime.store
        store.sweep_parts()
        finished, deleted = store.abandoned()
        if finished or deleted:
            self._runtime.publish()

    def _due(self, key: str, every: float, now: float) -> bool:
        return now - parse(self._state.read().get(key)) >= every

    def _mark(self, key: str, now: float) -> None:
        self._state.update(lambda data: {**data, key: iso(now)})

    def _collect(self, now: float) -> None:
        if not self._due("last_gc", GC_S, now):
            return
        runtime = self._runtime
        removed = retention.gc(
            runtime.store,
            now=now,
            keep_audio_days=schema.value(runtime.settings, "keep_audio_days"),
            keep_notes_days=schema.value(runtime.settings, "keep_notes_days"),
            bridge_on=runtime.handoff.receives(),
        )
        self._mark("last_gc", now)
        if any(removed.values()):
            runtime.publish()

    def _auto_handoff(self, now: float) -> None:
        runtime = self._runtime
        if not schema.value(runtime.settings, "auto_handoff") or runtime.handoff.state() != "on":
            return
        quiet = schema.value(runtime.settings, "handoff_minutes") * 60
        ready = [
            note
            for note in runtime.store.ls(state="transcribed", limit=None)
            if not note["hold"]
            and note["finished"]
            and now - parse(note["updated"]) >= quiet
            and self._may_retry(note, now)
            and runtime.store.transcript(note["id"]).strip()
        ]
        ready.sort(key=lambda note: (parse(note["created"]), note["id"]))
        for note in ready[:AUTO_PER_PASS]:
            if not self._send(note["id"], now):
                break

    def _may_retry(self, note: dict[str, Any], now: float) -> bool:
        failed = note.get("handoff_error")
        if not failed:
            return True
        asked = self._retry_at.get(note["id"])
        if asked is not None:
            return now >= asked
        return now >= parse(failed["at"]) + RETRY_S.get(failed["kind"], 0)

    def _send(self, nid: str, now: float) -> bool:
        """False when the rest of this pass should be left for later."""
        try:
            deliver(self._runtime.store, self._runtime.handoff, nid, now=False)
        except HandoffError as error:
            _log.warning("handoff: %s", error.kind)
            if error.retry_after:
                self._retry_at[nid] = now + error.retry_after
            self._runtime.publish()
            return error.kind not in TRY_LATER
        except NoteError as error:
            _log.warning("handoff: %s", error.code)
            return True
        self._retry_at.pop(nid, None)
        self._runtime.publish()
        return True

    def _poll(self, now: float) -> None:
        runtime = self._runtime
        if not self._due("last_poll", POLL_S, now) or not runtime.handoff.can_poll():
            return
        notes = {n["id"]: n for n in runtime.store.ls(state="handed-off", limit=None)}
        if not notes:
            return
        self._mark("last_poll", now)
        ids = list(notes)
        for start in range(0, len(ids), POLL_IDS):
            batch = ids[start : start + POLL_IDS]
            try:
                answers = runtime.handoff.poll(batch)
            except HandoffError as error:
                _log.warning("handoff poll: %s", error.kind)
                return
            for nid in batch:
                self._remember(notes[nid], answers.get(nid), now)
        runtime.publish()

    def _remember(self, note: dict[str, Any], answer: dict[str, Any] | None, now: float) -> None:
        before = note.get("remote") or {}
        if answer is None:
            state, error = before.get("state") or "queued", "unknown to the assistant"
        else:
            state, error = answer["state"], str(answer["error"] or "")[:300]
            sent = (note.get("handoff") or {}).get("version", 0)
            if state not in ("queued", "organized", "failed"):
                state = "queued"
            elif isinstance(answer["version"], int) and answer["version"] < sent:
                state = "queued"  # what it organised is an older text
        remote = {"state": state, "error": error, "checked": iso(now)}
        try:
            self._runtime.store.set_remote(note["id"], remote)
        except NoteError as gone:
            _log.warning("handoff poll: %s", gone.code)

    # --- the loop --------------------------------------------------------------------

    def kick(self) -> None:
        self._kick.set()

    def loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                result = self.step()
            except Exception as error:
                _log.warning("worker step: %s", type(error).__name__)
                result = self._last = "error"
            self.housekeeping()
            if result != "done":
                self._sleep(stop)

    def _sleep(self, stop: threading.Event) -> None:
        for _ in range(int(IDLE_WAIT_S / STOP_SLICE_S)):
            if stop.is_set() or self._kick.wait(STOP_SLICE_S):
                break
        self._kick.clear()
