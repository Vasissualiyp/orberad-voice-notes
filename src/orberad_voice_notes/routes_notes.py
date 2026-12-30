"""The routes that change one note: segment, edit, meta, retranscribe, skip-failed, delete,
handoff. `edit` and `meta` carry text, so they write their own audit line without it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from orberad.kernel.contrib import Policy, Route
from orberad.web.http import HttpError, Request, Response

from orberad_voice_notes import audio
from orberad_voice_notes.handoff import HandoffError, deliver
from orberad_voice_notes.routes import (
    BASE,
    MAX_SEGMENT_BODY,
    RATE,
    RATE_SEGMENT,
    Runtime,
    answer_errors,
    body_of,
    confirmed,
    note_answer,
)
from orberad_voice_notes.rows import takes_segments
from orberad_voice_notes.store import MAX_SEGMENTS, NoteError

MAX_MS = 600_000
MAX_MIME = 80
#: Room for the store's longest text, of any script, escaped in JSON.
MAX_EDIT_BODY = 3 * 1024 * 1024
META = ("title", "topic", "kind", "hold")


def _number(text: str | None, low: int, high: int) -> int | None:
    if not text or len(text) > 7 or not (text.isascii() and text.isdigit()):
        return None
    return int(text) if low <= int(text) <= high else None


def _segment(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        kind = req.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if kind != "application/octet-stream" and not kind.startswith("audio/"):
            raise HttpError(415, "not_audio", "content type must be audio or octet-stream")
        n = _number(req.arg("n"), 1, MAX_SEGMENTS)
        if n is None:
            raise HttpError(400, "bad_segment", f"n is 1 to {MAX_SEGMENTS}")
        ms = _number(req.arg("ms"), 0, MAX_MS)
        mime = req.arg("mime", "") or ""
        if ms is None:
            raise HttpError(400, "bad_request", "bad ms")
        if len(mime) > MAX_MIME or not mime.isascii() or not mime.isprintable():
            raise HttpError(400, "bad_request", "bad mime")
        nid = req.params["id"]
        if not takes_segments(runtime.store.get(nid)):
            raise HttpError(409, "finished", "this note is already finished")
        data = req.body
        if audio.sniff(data) is None:
            raise HttpError(415, "not_audio", "not an audio recording")
        if len(data) < audio.MIN_BYTES:
            raise HttpError(400, "too_short", "recording too short")
        if len(data) > runtime.stt.status().max_bytes:
            raise HttpError(413, "too_large", "recording too large")
        note = runtime.store.add_segment(nid, n, data, mime or kind, ms)
        runtime.changed()
        return note_answer(note)

    return handler


def _audited(action: str, req: Request, args: dict[str, Any], run: Callable[[], Any]) -> Any:
    """Run a change and write its audit line: ids, counts and field names only."""

    def line(result: str, code: str | None = None) -> None:
        req.app.audit.write(
            action,
            result=result,
            actor=req.actor,
            device_name=req.device.name if req.device else None,
            address=req.client,
            target=req.params["id"],
            args=args,
            code=code,
        )

    try:
        found = run()
    except (NoteError, HttpError) as error:
        line("error", error.code)
        raise
    line("ok")
    return found


def _edit(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        body = body_of(req, "text", "expect_rev")
        text, rev = body.get("text"), body.get("expect_rev")
        sizes = {"chars": len(text) if isinstance(text, str) else 0}

        def run() -> Any:
            if not isinstance(text, str) or type(rev) is not int:
                raise HttpError(400, "bad_request", "send text and expect_rev")
            note = runtime.store.edit(req.params["id"], text, rev)
            runtime.changed()
            return note_answer(note)

        return _audited("voice-notes.edit", req, sizes, run)

    return handler


def _meta(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        fields = body_of(req, *META)

        def run() -> Any:
            note = runtime.store.meta(req.params["id"], **fields)
            runtime.changed()
            return note_answer(note)

        return _audited("voice-notes.meta", req, {"fields": sorted(fields)}, run)

    return handler


def _retranscribe(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        confirmed(req)
        note = runtime.store.requeue(req.params["id"])
        runtime.changed()
        return note_answer(note)

    return handler


def _skip_failed(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        body_of(req)
        note = runtime.store.skip_failed(req.params["id"])
        runtime.changed()
        return note_answer(note)

    return handler


def _delete(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        confirmed(req)
        nid = req.params["id"]
        runtime.store.delete(nid)
        runtime.changed()
        return {"deleted": nid}

    return handler


def _handoff(runtime: Runtime) -> Callable[[Request], Any]:
    def handler(req: Request) -> Any:
        now = body_of(req, "now", "via").get("now", False)
        if not isinstance(now, bool):
            raise HttpError(400, "bad_request", "now is true or false")
        if runtime.handoff.state() != "on":
            raise HttpError(404, "off", "no assistant takes notes")
        nid = req.params["id"]
        note = runtime.store.get(nid)
        ready = note["state"] in ("transcribed", "handed-off", "organized")
        if not ready or not runtime.store.transcript(nid).strip():
            raise HttpError(409, "not_ready", "there is no finished transcript to hand over")
        try:
            note = deliver(runtime.store, runtime.handoff, nid, now=now)
        except HandoffError as error:
            runtime.publish()
            code = "off" if error.status == 404 else error.kind
            return Response.error(error.status, error.message, code)
        runtime.changed()
        return note_answer(note)

    return handler


def build(runtime: Runtime) -> list[Route]:
    def post(name: str, make: Callable, doc: str, **policy: Any) -> Route:
        policy.setdefault("rate", RATE)
        policy.setdefault("audit_text", False)  # ids, numbers and field names; never words
        path = f"{BASE}/notes/{{id}}/{name}"
        return Route("POST", path, answer_errors(make(runtime)), Policy(**policy), doc)

    upload = {
        "rate": RATE_SEGMENT,
        "own_rate": True,
        "audit": "voice-notes.segment",
        "body": "bytes",
        "max_body": MAX_SEGMENT_BODY,
    }
    return [
        post("segment", _segment, "upload one recorded segment", **upload),
        post("edit", _edit, "replace the transcript", max_body=MAX_EDIT_BODY),
        post("meta", _meta, "title, topic, kind and hold"),
        post(
            "retranscribe",
            _retranscribe,
            "transcribe again",
            human=True,
            audit="voice-notes.retranscribe",
        ),
        post("skip-failed", _skip_failed, "give up on failed segments", audit="voice-notes.skip"),
        post("delete", _delete, "delete a note", human=True, audit="voice-notes.delete"),
        post("handoff", _handoff, "hand a note over", human=True, audit="voice-notes.handoff"),
    ]
