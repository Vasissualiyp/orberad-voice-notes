"""The background worker against a store on disk, a pretend speech service and a fake clock."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from orberad.kernel.store import JsonStore
from orberad_voice.testing import FakeStt

from conftest import audio, make, nid
from orberad_voice_notes.handoff import Handoff
from orberad_voice_notes.routes import Runtime
from orberad_voice_notes.worker import TranscribeWorker


@pytest.fixture
def world(tmp_path, store, clock):
    published = []
    runtime = Runtime(
        store=store,
        settings={},
        clock=clock,
        publish=lambda: published.append(1),
        stt=FakeStt(),
        handoff=Handoff(None, clock=clock),
    )

    def worker():
        return TranscribeWorker(runtime, state=JsonStore(tmp_path / "worker.json"))

    return SimpleNamespace(
        runtime=runtime,
        store=store,
        clock=clock,
        stt=runtime.stt,
        published=published,
        new=worker,
        worker=worker(),
    )


def states(store, note=None):
    return [s["state"] for s in store.get(note or nid(1))["segments"]]


def test_transcribes_in_order_and_stitches(world):
    make(world.store, texts=("queue", "queue"))
    said = iter(["first", "second"])
    real = world.stt.transcribe

    def transcribe(data, **options):
        world.stt.text = next(said)
        return real(data, **options)

    world.stt.transcribe = transcribe
    assert [world.worker.step() for _ in range(3)] == ["done", "done", "idle"]
    assert world.store.transcript(nid(1)) == "first\n\nsecond"
    assert len(world.published) == 2
    assert [c["priority"] for c in world.stt.calls] == ["background", "background"]
    assert world.stt.calls[0]["mime"] == "audio/webm" and world.stt.calls[0]["ms"] == 1000


def test_a_dictation_jumps_the_lecture_backlog(world):
    world.store.create(nid(1), "lecture")
    world.store.add_segment(nid(1), 1, audio(), "audio/webm", 1000)
    world.clock.advance(60)
    make(world.store, 2, texts=("queue",))
    assert world.worker.step() == "done"
    assert states(world.store, nid(2)) == ["ok"] and states(world.store) == ["queued"]


@pytest.mark.parametrize("code", ["busy", "down", "unreachable", "timeout", "bad_answer"])
def test_transient_errors_back_off_without_a_try(world, code):
    make(world.store, texts=("queue",))
    world.stt.error = code
    waits = []
    for _ in range(9):
        assert world.worker.step() == "backoff"
        waits.append(world.worker.status()["backoff_s"])
        assert world.worker.step() == "backoff"
        world.clock.advance(waits[-1] + 1)
    assert waits == [5, 10, 20, 40, 80, 160, 300, 300, 300]
    assert world.store.get(nid(1))["segments"][0]["tries"] == 0
    assert world.worker.status()["error"]
    world.stt.error = None
    assert world.worker.step() == "done"
    assert world.worker.status()["error"] == ""


@pytest.mark.parametrize("code", ["quota", "refused", "model"])
def test_a_fault_of_the_account_pauses_everything_and_loses_nothing(world, code):
    make(world.store, texts=("queue",))
    make(world.store, 2, texts=("queue",))
    world.stt.error = code
    assert world.worker.step() == "backoff"
    status = world.worker.status()
    assert status["backoff_s"] == 600 and status["paused"] and status["queued"] == 2
    for _ in range(4):
        world.clock.advance(100)
        assert world.worker.step() == "backoff"
    assert len(world.stt.calls) == 1
    # still paused after a restart, and tried again once the ten minutes are over
    assert world.new().status()["paused"] == status["paused"]
    world.clock.advance(201)
    assert world.worker.status()["paused"] == ""
    assert world.worker.step() == "backoff"
    assert len(world.stt.calls) == 2
    seg = world.store.get(nid(1))["segments"][0]
    assert (seg["state"], seg["tries"], seg["error"]) == ("queued", 0, "")


def test_try_now_ends_the_pause(world):
    make(world.store, texts=("queue",))
    world.stt.error = "quota"
    world.worker.step()
    world.stt.error = None
    world.worker.try_now()
    assert world.worker.status()["paused"] == ""
    assert world.worker.step() == "done"
    assert states(world.store) == ["ok"]


def test_three_decode_errors_fail_the_segment(world):
    make(world.store, texts=("queue",))
    world.stt.error = "undecodable"
    assert [world.worker.step() for _ in range(4)] == ["error", "error", "error", "idle"]
    assert states(world.store) == ["failed"]
    assert world.store.get(nid(1))["state"] == "failed"


def test_an_unknown_exception_counts_a_try(world):
    make(world.store, texts=("queue",))

    def boom(data, **options):
        raise RuntimeError("the quick test secret")

    world.stt.transcribe = boom
    assert world.worker.step() == "error"
    seg = world.store.get(nid(1))["segments"][0]
    assert seg["tries"] == 1 and seg["error"] == "transcription failed"


def test_a_missing_or_linked_file_counts_a_try(world, tmp_path):
    make(world.store, texts=("queue", "queue"))
    first, second = (world.store.root / nid(1) / f"seg-{n:04d}.webm" for n in (1, 2))
    first.unlink()
    assert world.worker.step() == "error"
    assert world.store.get(nid(1))["segments"][0]["tries"] == 1
    for _ in range(2):
        world.worker.step()
    other = tmp_path / "other"
    other.write_bytes(audio())
    second.unlink()
    second.symlink_to(other)
    assert world.worker.step() == "error"
    assert world.stt.calls == []


def test_not_configured_is_off(world):
    make(world.store, texts=("queue",))
    world.stt.error = "off"
    assert world.worker.step() == "off"
    assert world.worker.step() == "backoff"
    assert world.worker.status()["backoff_s"] == 60
    assert states(world.store) == ["queued"]


def test_deleted_while_transcribing_is_ignored(world):
    make(world.store, texts=("queue",))
    real = world.stt.transcribe

    def transcribe(data, **options):
        world.store.delete(nid(1))
        return real(data, **options)

    world.stt.transcribe = transcribe
    assert world.worker.step() == "done"
    assert not (world.store.root / nid(1)).exists()


def test_a_restarted_worker_takes_what_is_queued(world):
    make(world.store, texts=("the quick test sentence", "queue"))
    assert world.new().step() == "done"
    assert states(world.store) == ["ok", "ok"]


def test_loop_stops_and_kick_wakes(world):
    make(world.store, texts=("queue",))
    stop = threading.Event()
    thread = threading.Thread(target=world.worker.loop, args=(stop,))
    thread.start()
    for _ in range(200):
        if states(world.store) == ["ok"]:
            break
        threading.Event().wait(0.02)
    world.worker.kick()
    stop.set()
    thread.join(2)
    assert not thread.is_alive() and states(world.store) == ["ok"]


def test_housekeeping(world):
    world.store.create(nid(1))
    world.store.create(nid(2))
    world.store.add_segment(nid(2), 1, audio(), "audio/webm", 1000)
    make(world.store, 3)
    part = world.store.root / nid(3) / ".seg-0002.abcd.part"
    part.write_bytes(b"x")
    old = world.clock.now() - 7200
    import os

    os.utime(part, (old, old))
    world.worker.housekeeping()
    assert not part.exists()
    world.clock.advance(86401)
    world.worker.housekeeping()
    assert [n["id"] for n in world.store.ls()] == [nid(3), nid(2)]
    assert world.store.get(nid(2))["finished"]
    assert not world.store.get(nid(3))["audio_gone"]
    world.clock.advance(31 * 86400)
    world.worker.housekeeping()
    assert world.store.get(nid(3))["audio_gone"]
