"""The routes under /api/x/voice-notes/: state, list, create, finish, export and audio.

Core's pipeline has checked the device, CSRF, the body size and the rate before a handler runs.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agentctl_core.kernel.clock import Clock
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.web.http import HttpError, Request, Response

from actl_voice_notes import limits, markdown, rows, schema
from actl_voice_notes.store import NoteError

if TYPE_CHECKING:
    from actl_voice_notes.handoff import Handoff
    from actl_voice_notes.store import Store
    from actl_voice_notes.worker import TranscribeWorker

BASE = "/api/x/voice-notes"
MAX_NOTE_S = 4 * 3600
#: The largest segment voice can be set to accept; the handler checks the real limit.
MAX_SEGMENT_BODY = 25_000_000
RATE, RATE_SEGMENT = "voice-notes", "voice-notes-seg"
STATES = ("recording", "transcribing", "transcribed", "handed-off", "organized", "failed")
MAX_LIMIT, DEFAULT_LIMIT = 500, 200


@dataclass
class Runtime:
    """What handlers and the worker share; `store` and what follows exist once core has booted."""

    store: Store
    settings: Mapping[str, Any]
    clock: Clock
    publish: Callable[[], None]
    stt: Any = None
    handoff: Handoff | None = None
    worker: TranscribeWorker | None = None

    def changed(self) -> None:
        """After a successful change: tell the pages and wake the worker."""
        self.publish()
        if self.worker is not None:
            self.worker.kick()


def answer_errors(handler: Callable[[Request], Any]) -> Callable[[Request], Any]:
    def run(req: Request) -> Any:
        try:
            return handler(req)
        except NoteError as error:
            return Response.error(error.status, error.message, error.code, **error.extra)

    return run


def body_of(req: Request, *fields: str) -> dict[str, Any]:
    """The request's JSON object, refused when it has a field that is not listed."""
    body = req.json if req.json is not None else {}
    unknown = sorted(set(body) - set(fields))
    if unknown:
        raise HttpError(400, "bad_request", f"unknown field {unknown[0][:40]}")
    return body


def confirmed(req: Request) -> None:
    if body_of(req, "confirm", "via").get("confirm") is not True:
        raise HttpError(400, "confirm_required", "confirm this action")


def row_of(note: dict[str, Any]) -> dict[str, Any]:
    return rows.row(note, edited=note["edited"])


def note_answer(note: dict[str, Any]) -> dict[str, Any]:
    return {"note": row_of(note)}


def usage(runtime: Runtime) -> dict[str, int]:
    return {
        "bytes": runtime.store.usage_bytes(),
        "max_bytes": runtime.store.limits.max_bytes_total,
        "free_bytes": shutil.disk_usage(limits.existing(runtime.store.root)).free,
    }


def _state(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        heard = runtime.stt.status()
        return {
            "v": 1,
            "stt": heard.configured,
            "handoff": runtime.handoff.state(),
            "auto_handoff": schema.value(runtime.settings, "auto_handoff"),
            "seg_seconds": schema.value(runtime.settings, "seg_seconds"),
            "keep_audio_days": schema.value(runtime.settings, "keep_audio_days"),
            "max_note_s": MAX_NOTE_S,
            "max_bytes": heard.max_bytes,
            # where the audio goes, in voice's words; "" with a voice that does not say
            "destination": getattr(heard, "destination", ""),
            "usage": usage(runtime),
            "worker": runtime.worker.status(),
        }

    return handler


def _list(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        state = req.arg("state") or None
        if state is not None and state not in STATES:
            raise HttpError(400, "bad_request", "unknown state")
        text = req.arg("limit") or str(DEFAULT_LIMIT)
        if not (text.isascii() and text.isdigit() and 1 <= int(text[:6]) <= MAX_LIMIT):
            raise HttpError(400, "bad_request", f"limit is 1 to {MAX_LIMIT}")
        found = runtime.store.ls(state=state, limit=int(text))
        return {"notes": [row_of(note) for note in found], "usage": usage(runtime)}

    return handler


def _get(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        nid = req.params["id"]
        note = runtime.store.get(nid)
        return {
            "note": row_of(note),
            "transcript": runtime.store.transcript(nid),
            "segments": rows.segments_view(note),
        }

    return handler


def _create(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        body = body_of(req, "id", "kind")
        nid, kind = body.get("id"), body.get("kind", "dictation")
        if not isinstance(nid, str) or not isinstance(kind, str):
            raise HttpError(400, "bad_request", "id and kind must be strings")
        if kind not in ("dictation", "lecture"):
            raise HttpError(400, "bad_request", "kind is dictation or lecture")
        note = runtime.store.create(nid, kind)
        runtime.changed()
        return note_answer(note)

    return handler


def _finish(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        body_of(req)
        note = runtime.store.finish(req.params["id"])
        runtime.changed()
        return note_answer(note)

    return handler


def _export(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        note = runtime.store.get(req.params["id"])
        text = runtime.store.transcript(note["id"])
        return Response(
            status=200,
            body=markdown.raw(note, text, int(note.get("hv") or 0)).encode(),
            content_type="text/markdown; charset=utf-8",
            headers={"content-disposition": f'attachment; filename="{note["id"]}.md"'},
        )

    return handler


def _audio(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        nid, wanted = req.params["id"], req.params["n"]
        note = runtime.store.get(nid)
        seg = next((s for s in note["segments"] if str(s["n"]) == wanted), None)
        if seg is None or note.get("audio_gone"):
            raise HttpError(404, "not_found", "no such recording")
        try:
            data = runtime.store.read_segment(nid, seg, MAX_SEGMENT_BODY)
        except (NoteError, OSError):
            raise HttpError(404, "not_found", "no such recording") from None
        return Response(status=200, body=data, content_type=seg["mime"])

    return handler


def _retry(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        body_of(req)
        runtime.worker.try_now()
        return {"worker": runtime.worker.status()}

    return handler


def build(runtime: Runtime) -> list[Route]:
    from actl_voice_notes import routes_notes

    def read(path: str, make: Callable, doc: str, rate: str | None = None) -> Route:
        handler = answer_errors(make(runtime))
        return Route("GET", f"{BASE}/{path}", handler, Policy(rate=rate), doc)

    def write(path: str, make: Callable, doc: str, audit: str) -> Route:
        handler = answer_errors(make(runtime))
        return Route(
            "POST", f"{BASE}/{path}", handler, Policy(rate=RATE, audit=audit, audit_text=False), doc
        )

    return [
        read("state", _state, "what is configured and in use"),
        read("notes", _list, "the notes, newest first"),
        read("notes/{id}", _get, "one note with its transcript"),
        read("notes/{id}/export", _export, "a note as Markdown"),
        read("notes/{id}/audio/{n}", _audio, "one recorded segment", RATE_SEGMENT),
        write("retry", _retry, "end a pause of transcription", "voice-notes.retry"),
        write("notes", _create, "start a note", "voice-notes.create"),
        write("notes/{id}/finish", _finish, "the recording of a note ended", "voice-notes.finish"),
        *routes_notes.build(runtime),
    ]
