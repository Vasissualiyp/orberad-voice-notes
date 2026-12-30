"""The routes, in a server in this process, with a pretend speech service."""

from __future__ import annotations

import dataclasses
import tomllib
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from actl_voice.testing import FakeStt
from agentctl_core.testing import web

from actl_voice_notes import VoiceNotes
from conftest import audio, nid

BASE = "/api/x/voice-notes"
NOTE = nid(1)


class FakeVoice:
    """Stands for the voice plugin: owner `voice`, providing `voice.stt`."""

    id = owner = "voice"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(self, stt: Any = None) -> None:
        self.stt = stt or FakeStt()

    def register(self, api: Any) -> None:
        api.services.provide("voice.stt", self.stt, version="1.0")


@contextmanager
def serving(*, settings=None, stt=None, bridge=None, extra=(), **options):
    """A booted server; `bridge` is a FakeBridge the command-bridge plugin talks to."""
    config = {"plugins": {"voice-notes": {"min_free_gb": 0, **(settings or {})}}}
    contributors = [FakeVoice(stt), VoiceNotes(), *extra]
    if bridge is not None:
        from actl_command_bridge import Extension

        config["plugins"] |= tomllib.loads(bridge.config_toml())["plugins"]
        contributors.append(Extension())
    with web.InProcessServer(contributors, settings=config, **options) as server:
        notes = contributors[1]
        yield SimpleNamespace(
            server=server, http=server.session(), runtime=notes.runtime, stt=contributors[0].stt
        )


@pytest.fixture
def world():
    with serving() as found:
        yield found


def create(http, note=NOTE, **more):
    return http.post(f"{BASE}/notes", {"id": note, **more})


def upload(http, note=NOTE, n=1, data=None, *, ms=1000, kind="audio/webm", query=None):
    query = f"n={n}&mime=audio%2Fwebm&ms={ms}" if query is None else query
    body = audio() if data is None else data
    return http.post(f"{BASE}/notes/{note}/segment?{query}", body, {"content-type": kind})


def act(http, action, body=None, note=NOTE):
    return http.post(f"{BASE}/notes/{note}/{action}", body or {})


def record(world, note=NOTE, segments=1):
    """A finished note with every segment transcribed."""
    assert create(world.http, note).status == 200
    for n in range(1, segments + 1):
        assert upload(world.http, note, n).status == 200
    assert act(world.http, "finish", note=note).status == 200
    while world.runtime.worker.step() == "done":
        pass
    return world.http.get(f"{BASE}/notes/{note}").json()


def test_round_trip(world):
    found = record(world, segments=2)
    note = found["note"]
    assert note["state"] == "transcribed" and note["ok"] == 2 and note["audio"]
    assert found["transcript"] == f"{world.stt.text}\n\n{world.stt.text}"
    assert [s["n"] for s in found["segments"]] == [1, 2]
    folder = world.runtime.store.root / NOTE
    for path in folder.iterdir():
        assert path.stat().st_mode & 0o777 == 0o600, path.name
    assert folder.stat().st_mode & 0o777 == 0o700


def test_state_and_list(world):
    state = world.http.get(f"{BASE}/state").json()
    assert state["stt"] is True and state["handoff"] == "off" and state["seg_seconds"] == 60
    assert state["auto_handoff"] is False and state["max_note_s"] == 14400
    assert state["usage"]["free_bytes"] > 0 and state["worker"]["queued"] == 0
    record(world)
    listed = world.http.get(f"{BASE}/notes?state=transcribed&limit=5").json()
    assert [n["id"] for n in listed["notes"]] == [NOTE]
    assert listed["usage"]["bytes"] == 2000
    assert world.http.get(f"{BASE}/notes?state=failed").json()["notes"] == []
    for bad in ("limit=0", "limit=501", "limit=x", "state=nothing"):
        assert world.http.get(f"{BASE}/notes?{bad}").status == 400, bad


def test_a_paused_transcription_is_said_and_can_be_retried(world):
    world.stt.error = "quota"
    record(world)
    state = world.http.get(f"{BASE}/state").json()
    assert "used up" in state["worker"]["paused"] and state["worker"]["queued"] == 1
    assert world.server.session(role="viewer").post(f"{BASE}/retry", {}).status == 403
    world.stt.error = None
    assert world.http.post(f"{BASE}/retry", {}).status == 200
    assert world.runtime.worker.step() == "done"
    assert world.http.get(f"{BASE}/state").json()["worker"]["paused"] == ""


def test_state_says_where_the_audio_goes(world):
    assert world.http.get(f"{BASE}/state").json()["destination"] == ""
    heard = world.stt.status()
    said = dataclasses.replace(heard, destination="speech.example.com")
    world.stt.status = lambda: said
    state = world.http.get(f"{BASE}/state").json()
    assert state["destination"] == "speech.example.com"


def test_create_and_segment_retry_are_idempotent(world):
    first = create(world.http).json()["note"]
    assert create(world.http).json()["note"]["created"] == first["created"]
    assert upload(world.http).json()["note"]["segments"] == 1
    again = upload(world.http)
    assert again.status == 200 and again.json()["note"]["segments"] == 1
    assert act(world.http, "finish").status == 200
    assert act(world.http, "finish").status == 200


def test_create_is_checked(world):
    assert create(world.http, "../x").status == 404
    assert create(world.http, NOTE, kind="song").status == 400
    refused = world.http.post(f"{BASE}/notes", {"id": NOTE, "title": "x"})
    assert refused.status == 400 and "unknown field title" in refused.json()["error"]


def test_segment_checks_in_order(world):
    def refused(reply, status, code):
        assert (reply.status, reply.json()["code"]) == (status, code), reply.body

    refused(upload(world.http, kind="application/json"), 415, "not_audio")
    refused(upload(world.http, query="n=0&ms=1"), 400, "bad_segment")
    refused(upload(world.http, query="n=401&ms=1"), 400, "bad_segment")
    refused(upload(world.http, query="n=1&ms=600001"), 400, "bad_request")
    refused(upload(world.http, nid(9)), 404, "not_found")
    create(world.http)
    refused(upload(world.http, data=b"x" * 2000), 415, "not_audio")
    refused(upload(world.http, data=audio(size=100)), 400, "too_short")
    upload(world.http)
    act(world.http, "finish")
    refused(upload(world.http, n=2), 409, "finished")


def test_a_note_the_sweep_finished_still_takes_uploads(world):
    create(world.http)
    upload(world.http)
    world.runtime.store.finish(NOTE, swept=True)  # what the sweep does after a quiet day
    reply = upload(world.http, n=2)
    assert reply.status == 200 and reply.json()["note"]["segments"] == 2
    assert act(world.http, "finish").status == 200
    refused = upload(world.http, n=3)
    assert (refused.status, refused.json()["code"]) == (409, "finished")


def test_finish_without_a_segment(world):
    create(world.http)
    reply = act(world.http, "finish")
    assert (reply.status, reply.json()["code"]) == (409, "nothing_recorded")


def test_segment_larger_than_voice_takes():
    stt = FakeStt()
    with serving(stt=stt) as world:
        create(world.http)
        reply = upload(world.http, data=audio(size=8_000_001))
        assert (reply.status, reply.json()["code"]) == (413, "too_large")


def test_storage_full():
    with serving(settings={"max_gb": 0.000001}) as world:
        create(world.http)
        reply = upload(world.http)
        assert (reply.status, reply.json()["code"]) == (507, "storage_full")


def test_edit_meta_and_conflict(world):
    rev = record(world)["note"]["rev"]
    edited = act(world.http, "edit", {"text": "new words", "expect_rev": rev})
    assert edited.status == 200 and edited.json()["note"]["edited"]
    stale = act(world.http, "edit", {"text": "other", "expect_rev": rev})
    assert stale.status == 409 and stale.json()["current"] == edited.json()["note"]["rev"]
    assert act(world.http, "edit", {"text": "x" * 200_001, "expect_rev": 1}).status == 413
    assert act(world.http, "edit", {"text": 3, "expect_rev": 1}).status == 400
    named = act(world.http, "meta", {"title": "A", "topic": "B", "hold": True, "kind": "lecture"})
    note = named.json()["note"]
    assert (note["title"], note["topic"], note["hold"], note["kind"]) == ("A", "B", True, "lecture")
    assert act(world.http, "meta", {"hold": "yes"}).status == 400
    assert act(world.http, "meta", {"state": "x"}).status == 400


def test_edit_while_recording_is_not_ready(world):
    create(world.http)
    reply = act(world.http, "edit", {"text": "a", "expect_rev": 1})
    assert (reply.status, reply.json()["code"]) == (409, "not_ready")


def test_skip_retranscribe_delete(world):
    world.stt.error = "undecodable"
    found = record(world)
    for _ in range(2):
        world.runtime.worker.step()
    assert world.http.get(f"{BASE}/notes/{NOTE}").json()["note"]["state"] == "failed", found
    assert act(world.http, "skip-failed").json()["note"]["skipped"] == 1
    assert act(world.http, "retranscribe", {"via": "click"}).json()["code"] == "confirm_required"
    assert act(world.http, "retranscribe", {"confirm": True}).json()["code"] == "human_only"
    again = act(world.http, "retranscribe", {"confirm": True, "via": "click"})
    assert again.status == 200 and again.json()["note"]["queued"] == 1
    assert act(world.http, "delete", {"confirm": True, "via": "click", "x": 1}).status == 400
    assert act(world.http, "delete", {"confirm": True, "via": "key"}).json() == {"deleted": NOTE}
    assert world.http.get(f"{BASE}/notes/{NOTE}").status == 404


def test_export_and_audio(world):
    record(world)
    exported = world.http.get(f"{BASE}/notes/{NOTE}/export")
    assert exported.headers["content-type"].startswith("text/markdown")
    assert exported.headers["content-disposition"] == f'attachment; filename="{NOTE}.md"'
    text = exported.body.decode()
    assert text.startswith("---\nsource: actl-voice-notes\n") and "version: 0\n" in text
    played = world.http.get(f"{BASE}/notes/{NOTE}/audio/1")
    assert played.body == audio() and played.headers["content-type"] == "audio/webm"
    assert world.http.get(f"{BASE}/notes/{NOTE}/audio/2").status == 404
    world.runtime.store.drop_audio(NOTE)
    assert world.http.get(f"{BASE}/notes/{NOTE}/audio/1").status == 404


def test_handoff_is_off_without_a_bridge(world):
    record(world)
    reply = act(world.http, "handoff", {"via": "click"})
    assert (reply.status, reply.json()["code"]) == (404, "off")


def test_viewer_and_csrf(world):
    viewer = world.server.session(role="viewer")
    assert viewer.get(f"{BASE}/state").status == 403
    assert viewer.get(f"{BASE}/notes").status == 403
    assert create(viewer).status == 403
    sent = {"origin": world.http.origin, "cookie": world.http.cookie}
    body = b'{"id": "' + NOTE.encode() + b'"}'
    reply = world.http.raw(
        "POST", f"{BASE}/notes", body, {**sent, "content-type": "application/json"}
    )
    assert reply.status == 403


def test_segment_rate_limit():
    from agentctl_core.kernel.clock import FakeClock

    with serving(clock=FakeClock()) as world:
        create(world.http)
        replies = [upload(world.http).status for _ in range(121)]
        assert replies == [200] * 120 + [429]
