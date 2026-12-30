"""One directory per note: the record, the segment audio and the transcripts.

Every change runs under one lock of the whole store, so limits are checked and applied at once
and a deleted note cannot come back. Notes returned here carry `edited` (there is an `edited.md`),
which is never written into `note.json`.
"""

from __future__ import annotations

import os
import secrets
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from agentctl_core.kernel import text as texts
from agentctl_core.kernel.clock import Clock, iso, parse
from agentctl_core.kernel.errors import StoreError
from agentctl_core.kernel.store import JsonStore, ensure_dir

from actl_voice_notes import audio, ids, rows
from actl_voice_notes.limits import Limits, check_space, clean_meta
from actl_voice_notes.rows import derive, takes_segments

KINDS = ("dictation", "lecture")
MAX_SEGMENTS = 400
MAX_EDIT = 200_000
LECTURE_AFTER_MS = 180_000
MAX_TRIES = 3
MAX_MS = 600_000
DONE_STATES = ("transcribed", "handed-off", "organized")


class NoteError(Exception):
    def __init__(self, code: str, message: str, status: int, **extra: Any) -> None:
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra


class Store:
    def __init__(self, root: Path, *, clock: Clock, limits: Limits) -> None:
        self.root, self.clock, self.limits = Path(root), clock, limits
        self._lock = JsonStore(self.root / "store.json")  # only its lock is used

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Held by every change; re-entrant within a thread."""
        with self._lock.lock():
            yield

    def _dir(self, nid: str) -> Path:
        if not ids.valid(nid):
            raise NoteError("not_found", "no such note", 404)
        return self.root / nid

    def get(self, nid: str) -> dict:
        directory = self._dir(nid)
        path = directory / "note.json"
        if directory.is_symlink() or not path.is_file():
            raise NoteError("not_found", "no such note", 404)
        note = JsonStore(path, clock=self.clock).read()
        if note.get("id") != nid:
            raise NoteError("not_found", "no such note", 404)
        note["edited"] = (directory / "edited.md").is_file()
        return note

    def _all(self) -> list[dict]:
        try:
            names = os.listdir(self.root)
        except FileNotFoundError:
            return []
        notes = []
        for name in filter(ids.valid, names):
            try:
                notes.append(self.get(name))
            except (NoteError, StoreError):  # deleted meanwhile, or unreadable
                continue
        return notes

    def ls(self, state: str | None = None, limit: int | None = 200) -> list[dict]:
        notes = [n for n in self._all() if state is None or n["state"] == state]
        notes.sort(key=lambda n: (parse(n["created"]), n["id"]), reverse=True)
        return notes if limit is None else notes[:limit]

    def count(self) -> int:
        return len(self._all())

    def open_count(self) -> int:
        return sum(1 for n in self._all() if not n["finished"])

    def usage_bytes(self) -> int:
        notes = (n for n in self._all() if not n["audio_gone"])
        return sum(s["bytes"] for n in notes for s in n["segments"])

    def transcript(self, nid: str) -> str:
        self.get(nid)
        directory = self._dir(nid)
        for name in ("edited.md", "transcript.md"):
            found = audio.read_text(directory / name)
            if found is not None:
                return found
        return ""

    def _write(self, note: dict, *, touch: bool = True) -> dict:
        """Derive the state, keep `done_at` in step with it and save. Lock held."""
        note["state"] = derive(note)
        unfinished = any(s["state"] in ("queued", "failed") for s in note["segments"])
        now = iso(self.clock.now())
        if note["state"] not in DONE_STATES or unfinished:
            note["done_at"] = None
        elif not note.get("done_at"):
            note["done_at"] = now
        if touch:
            note["updated"] = now
        stored = {k: v for k, v in note.items() if k != "edited"}
        path = self._dir(note["id"]) / "note.json"
        saved = JsonStore(path, clock=self.clock).write(stored)
        return {**saved, "edited": (path.parent / "edited.md").is_file()}

    def _stitch(self, note: dict) -> None:
        directory = self._dir(note["id"])
        parts = []
        for seg in note["segments"]:
            if seg["state"] != "ok":
                continue
            said = audio.read_text(directory / f"seg-{seg['n']:04d}.txt")
            if said and said.strip():
                parts.append(" ".join(said.split()))
        stitched = "\n\n".join(parts)
        audio.write_atomic(directory / "transcript.md", stitched.encode("utf-8", "replace"))
        edited = audio.read_text(directory / "edited.md")
        note["chars"] = len(stitched if edited is None else edited)

    def create(self, nid: str, kind: str = "dictation") -> dict:
        directory = self._dir(nid)
        if kind not in KINDS:
            raise NoteError("bad_request", "unknown kind", 400)
        with self.locked():
            if directory.is_symlink():
                raise NoteError("not_found", "no such note", 404)
            if (directory / "note.json").is_file():
                return self.get(nid)
            if self.count() >= self.limits.max_notes:
                raise NoteError("too_many_notes", "there are too many notes", 409)
            if self.open_count() >= self.limits.max_open:
                raise NoteError("too_many_open", "too many unfinished recordings", 409)
            ensure_dir(directory)
            return self._write(rows.new_note(nid, kind, iso(self.clock.now())))

    def add_segment(self, nid: str, n: int, data: bytes, mime: str, ms: int) -> dict:
        """Store segment `n` (from 1); the same `n` again changes nothing (an upload retry)."""
        base = mime.partition(";")[0].strip().lower()
        if not (base.startswith("audio/") or base == "application/octet-stream"):
            raise NoteError("not_audio", "not an audio recording", 415)
        if type(n) is not int or not 1 <= n <= MAX_SEGMENTS:
            raise NoteError("bad_segment", "bad segment number", 400)
        if type(ms) is not int or not 0 <= ms <= MAX_MS:
            raise NoteError("bad_request", "bad segment length", 400)
        with self.locked():
            note = self.get(nid)
            if not takes_segments(note):
                raise NoteError("finished", "the note is finished", 409)
            ext = self._check_audio(data)
            if any(s["n"] == n for s in note["segments"]):
                return note
            check_space(self.root, self.usage_bytes(), len(data), self.limits)
            audio.write_atomic(self._dir(nid) / f"seg-{n:04d}.{ext}", data)
            note["segments"].append(
                {"n": n, "bytes": len(data), "ms": ms, "ext": ext, "mime": audio.MIME[ext],
                 "state": "queued", "tries": 0, "error": "",
                 **({"late": True} if note["edited"] else {})}
            )  # fmt: skip
            note["segments"].sort(key=lambda s: s["n"])
            if note["finished"]:  # a late part: what was handed over lacks it
                note.update(handoff=None, handoff_error=None, remote=None)
            return self._write(note)

    def _check_audio(self, data: bytes) -> str:
        """The file extension of an acceptable segment."""
        kind = audio.sniff(data)
        if kind is None:
            raise NoteError("not_audio", "not an audio recording", 415)
        if len(data) < audio.MIN_BYTES:
            raise NoteError("too_short", "the recording is too short", 400)
        if len(data) > self.limits.seg_max_bytes:
            raise NoteError("too_large", "the recording is too large", 413)
        return audio.EXT[kind]

    def finish(self, nid: str, *, swept: bool = False) -> dict:
        """The recording ended; `swept` when nobody finished it and the sweep does."""
        with self.locked():
            note = self.get(nid)
            if note["finished"]:
                if not swept and note.get("swept"):
                    note["swept"] = False  # the recording device has ended it after all
                    return self._write(note, touch=False)
                return note
            if not note["segments"]:
                raise NoteError("nothing_recorded", "nothing was recorded", 409)
            note["finished"] = True
            note["swept"] = swept
            if sum(s["ms"] for s in note["segments"]) > LECTURE_AFTER_MS:
                note["kind"] = "lecture"
            self._stitch(note)
            return self._write(note)

    # segments and the worker

    def next_segment(self) -> tuple[str, dict] | None:
        """Finished dictations first, then the oldest note; within a note by number."""
        notes = sorted(
            self._all(),
            key=lambda n: (
                not (n["finished"] and n["kind"] == "dictation"),
                parse(n["created"]),
                n["id"],
            ),
        )
        for note in notes:
            for seg in note["segments"]:
                if seg["state"] == "queued":
                    return note["id"], seg
        return None

    def segment_path(self, nid: str, seg: dict) -> Path:
        n, ext = seg.get("n"), seg.get("ext")
        if type(n) is not int or ext not in audio.MIME:
            raise NoteError("not_found", "no such segment", 404)
        return self._dir(nid) / f"seg-{n:04d}.{ext}"

    def read_segment(self, nid: str, seg: dict, max_bytes: int) -> bytes:
        """The audio, only from a regular file (no link) of at most `max_bytes`."""
        try:
            return audio.read_capped(self.segment_path(nid, seg), max_bytes)
        except FileNotFoundError:
            raise NoteError("not_found", "the audio is gone", 404) from None
        except OverflowError:
            raise NoteError("too_large", "the recording is too large", 413) from None
        except OSError:
            raise NoteError("bad_file", "the audio cannot be read", 409) from None

    def segment_done(
        self,
        nid: str,
        n: int,
        *,
        text: str | None = None,
        error: str | None = None,
        count_try: bool = True,
    ) -> dict:
        """The result for a queued segment: its text ("" for silence) or why it failed."""
        with self.locked():
            note = self.get(nid)
            seg = next((s for s in note["segments"] if s["n"] == n), None)
            if seg is None:
                raise NoteError("not_found", "no such segment", 404)
            if seg["state"] != "queued":
                return note
            if text is not None:
                path = self._dir(nid) / f"seg-{n:04d}.txt"
                audio.write_atomic(path, text.encode("utf-8", "replace"))
                if "late" in seg:
                    edited = path.with_name("edited.md")
                    audio.add_late(edited, seg, text, save=lambda: self._write(note))
                seg.update(state="ok", error="")
            else:
                seg["error"] = texts.one_line(error, 200) or "transcription failed"
                seg["tries"] += 1 if count_try else 0
                if seg["tries"] >= MAX_TRIES:
                    seg["state"] = "failed"
            note["error"] = next((s["error"] for s in note["segments"] if s["error"]), "")
            self._stitch(note)
            return self._write(note)

    def skip_failed(self, nid: str) -> dict:
        with self.locked():
            note = self.get(nid)
            failed = [s for s in note["segments"] if s["state"] == "failed"]
            if not failed:
                return note
            for seg in failed:
                seg.update(state="skipped", error="")
            note["error"] = next((s["error"] for s in note["segments"] if s["error"]), "")
            self._stitch(note)
            return self._write(note)

    def requeue(self, nid: str) -> dict:
        """Transcribe again from the kept audio; an edit and the handoff are undone."""
        with self.locked():
            note = self.get(nid)
            if note["audio_gone"]:
                raise NoteError("audio_gone", "the audio was removed", 409)
            if not note["finished"]:
                raise NoteError("not_ready", "the note is still recording", 409)
            for seg in note["segments"]:
                seg.update(state="queued", tries=0, error="")
            (self._dir(nid) / "edited.md").unlink(missing_ok=True)
            note.update(error="", handoff=None, handoff_error=None, remote=None, done_at=None)
            self._stitch(note)
            return self._write(note)

    # the owner's changes

    def edit(self, nid: str, text: str, expect_rev: int) -> dict:
        """Keep the owner's text. It is handed over again, so the earlier handoff is forgotten."""
        if not isinstance(text, str):
            raise NoteError("bad_request", "text must be a string", 400)
        if len(text) > MAX_EDIT:
            raise NoteError("too_large", "the text is too long", 413)
        with self.locked():
            note = self.get(nid)
            if note["state"] in ("recording", "transcribing"):
                raise NoteError("not_ready", "the transcript is not ready", 409)
            if expect_rev != note["rev"]:
                raise NoteError("conflict", "changed meanwhile", 409, current=note["rev"])
            audio.write_atomic(self._dir(nid) / "edited.md", text.encode("utf-8", "replace"))
            note.update(chars=len(text), handoff=None, handoff_error=None, remote=None)
            note["done_at"] = None
            return self._write(note)

    def meta(self, nid: str, **fields: Any) -> dict:
        try:
            fields = clean_meta(fields)
        except ValueError as error:
            raise NoteError("bad_request", str(error), 400) from None
        with self.locked():
            note = self.get(nid)
            if note["state"] == "organized":
                raise NoteError("organized", "the note is already organized", 409)
            if note["hold"] and fields.get("hold") is False and note["state"] == "transcribed":
                note["done_at"] = None  # the retention time starts when it is released
            note.update(fields)
            return self._write(note)

    def handed_off(self, nid: str, *, ref: str, sha: str, version: int) -> dict:
        with self.locked():
            note = self.get(nid)
            if note["state"] not in DONE_STATES:
                raise NoteError("not_ready", "the transcript is not ready", 409)
            if note["state"] == "transcribed":
                note["done_at"] = None
            at = iso(self.clock.now())
            note["handoff"] = {"at": at, "ref": ref, "sha": sha, "version": version}
            note.update(hv=version, handoff_error=None, remote=None)
            return self._write(note)

    def handoff_failed(self, nid: str, kind: str, message: str) -> dict:
        with self.locked():
            note = self.get(nid)
            at = iso(self.clock.now())
            message = texts.one_line(message, 300)
            note["handoff_error"] = {"at": at, "kind": kind, "message": message}
            return self._write(note, touch=False)

    def set_remote(self, nid: str, remote: dict) -> dict:
        """What the program says about a handed over note; ignored once the handoff is gone."""
        with self.locked():
            note = self.get(nid)
            if not note.get("handoff"):
                return note
            note["remote"] = dict(remote)
            return self._write(note, touch=False)

    # removing

    def drop_audio(self, nid: str) -> None:
        """Remove the segment audio; texts and the record stay."""
        with self.locked():
            note = self.get(nid)
            # recorded first: a crash in between leaves files nobody needs, never a record that
            # promises audio which is gone (a retranscribe would then lose the transcript)
            note["audio_gone"] = True
            self._write(note, touch=False)
            audio.remove_segments(self._dir(nid))

    def delete(self, nid: str) -> None:
        """Renamed away first: a crash leaves no half note, and the sweep removes the rest."""
        with self.locked():
            self.get(nid)
            doomed = self.root / f".del-{nid}-{secrets.token_hex(4)}"
            os.rename(self._dir(nid), doomed)
            shutil.rmtree(doomed)

    def sweep_parts(self, older_s: float = 3600) -> int:
        """Remove what interrupted writes and deletes left behind."""
        from actl_voice_notes import retention

        return retention.sweep_parts(self, older_s)

    def abandoned(self, after_s: float = 86400) -> tuple[list[str], list[str]]:
        """Finish (with segments) or delete (without) notes nobody finished for `after_s`."""
        from actl_voice_notes import retention

        return retention.abandoned(self, after_s)
