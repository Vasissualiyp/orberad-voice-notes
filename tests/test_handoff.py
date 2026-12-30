"""The adapter and the automatic handoff against the bridge's fake program."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import BRIDGE, NO_BRIDGE

if BRIDGE is None:
    pytest.skip(NO_BRIDGE, allow_module_level=True)

from orberad.kernel.store import JsonStore
from orberad_voice.testing import FakeStt

import fake_notes_area
from conftest import make, nid
from orberad_voice_notes.handoff import Handoff, HandoffError, deliver
from orberad_voice_notes.routes import Runtime
from orberad_voice_notes.worker import TranscribeWorker
from test_routes import BASE, act, record, serving

pytest_plugins = ["orberad_command_bridge.testing.pytest_plugin"]


@pytest.fixture
def bridge(fake_bridge):
    fake_bridge.area("notes", "fake_notes_area")
    return fake_bridge


@pytest.fixture
def world(tmp_path, store, clock, bridge):
    handoff = Handoff(bridge.client(clock=clock), clock=clock)
    runtime = Runtime(
        store=store,
        settings={"auto_handoff": True},
        clock=clock,
        publish=lambda: None,
        stt=FakeStt(),
        handoff=handoff,
    )
    worker = TranscribeWorker(runtime, state=JsonStore(tmp_path / "worker.json"))
    return SimpleNamespace(
        runtime=runtime,
        store=store,
        clock=clock,
        handoff=handoff,
        worker=worker,
        bridge=bridge,
    )


def sent(bridge):
    return [c for c in bridge.calls() if c["verb"] == "notes.ingest"]


def quiet(world, minutes=11):
    world.clock.advance(minutes * 60)
    world.worker.housekeeping()


def state_of(world, number=1):
    return world.store.get(nid(number))["state"]


def test_states(fake_bridge, clock):
    assert Handoff(None, clock=clock).state() == "off"
    from orberad_command_bridge.settings import BridgeConfig

    client = fake_bridge.client()
    assert Handoff(client, clock=clock).state() == "unsupported"
    assert not Handoff(client, clock=clock).receives()
    client.configure(BridgeConfig())
    assert Handoff(client, clock=clock).state() == "unconfigured"
    fake_bridge.area("notes", "fake_notes_area")
    other = fake_bridge.client()
    other.describe(refresh=True)  # the answer without the area is still remembered
    assert Handoff(other, clock=clock).state() == "on"


def test_an_unreachable_program_still_receives(fake_bridge, clock):
    fake_bridge.area("notes", "fake_notes_area")
    fake_bridge.mode("*", "exit:3")
    handoff = Handoff(fake_bridge.client(), clock=clock)
    assert handoff.state() == "unsupported" and handoff.receives()


def test_ingest_sends_markdown_and_keeps_the_version(world):
    make(world.store)
    note = deliver(world.store, world.handoff, nid(1), now=False)
    assert note["state"] == "handed-off" and note["hv"] == 1
    assert note["handoff"]["version"] == 1 and len(note["handoff"]["sha"]) == 64
    call = sent(world.bridge)[0]
    params = call["request"]["params"]
    assert params["markdown"].startswith("---\nsource: orberad-voice-notes\n")
    assert "the quick test sentence" in params["markdown"] and params["version"] == 1
    assert call["argv_extra"] == [] and call["request"]["write"] is True
    again = deliver(world.store, world.handoff, nid(1), now=True)
    assert again["hv"] == 1 and sent(world.bridge)[-1]["request"]["params"]["version"] == 1


def test_after_retranscribe_the_version_rises(world):
    make(world.store)
    deliver(world.store, world.handoff, nid(1), now=False)
    world.store.requeue(nid(1))
    world.store.segment_done(nid(1), 1, text="other words")
    assert deliver(world.store, world.handoff, nid(1), now=False)["hv"] == 2
    assert fake_notes_area.load(world.bridge.state_dir)[nid(1)]["version"] == 2


def test_an_edit_during_the_call_is_not_marked(world):
    make(world.store)
    real = world.handoff.ingest

    def ingest(note, text, *, now):
        found = real(note, text, now=now)
        world.store.edit(nid(1), "changed", world.store.get(nid(1))["rev"])
        return found

    world.handoff.ingest = ingest
    assert deliver(world.store, world.handoff, nid(1), now=False)["state"] == "transcribed"


@pytest.mark.parametrize(
    ("mode", "kind", "status"),
    [("fail:usage", "usage", 502), ("fail:lock", "lock", 503), ("hang", "upstream", 503)],
)
def test_failures(world, mode, kind, status):
    make(world.store)
    assert world.handoff.state() == "on"
    world.bridge.mode("notes.ingest", mode)
    with pytest.raises(HandoffError) as raised:
        deliver(world.store, world.handoff, nid(1), now=False)
    assert (raised.value.kind, raised.value.status) == (kind, status)
    note = world.store.get(nid(1))
    assert note["state"] == "transcribed" and note["handoff_error"]["kind"] == kind


def test_auto_waits_for_quiet_and_skips_held_notes(world):
    make(world.store, 1)
    make(world.store, 2)
    world.store.meta(nid(2), hold=True)
    world.worker.housekeeping()
    assert sent(world.bridge) == []
    quiet(world)
    assert state_of(world, 1) == "handed-off" and state_of(world, 2) == "transcribed"


def test_auto_is_off_by_default(world):
    make(world.store)
    world.runtime.settings = {}
    quiet(world)
    assert sent(world.bridge) == []


def test_auto_sends_five_a_pass(world):
    for number in range(1, 8):
        make(world.store, number)
    quiet(world)
    assert len(sent(world.bridge)) == 5
    assert [state_of(world, n) for n in (1, 5, 6)] == ["handed-off", "handed-off", "transcribed"]
    quiet(world)
    assert len(sent(world.bridge)) == 7


def test_auto_retries_a_refused_note_after_six_hours(world):
    make(world.store)
    world.bridge.mode("notes.ingest", "fail:usage")
    quiet(world)
    assert len(sent(world.bridge)) == 1
    quiet(world, 5 * 60)
    assert len(sent(world.bridge)) == 1
    world.bridge.mode("notes.ingest", "ok")
    quiet(world, 61)
    assert state_of(world) == "handed-off"


def test_auto_stops_when_the_program_cannot_take_more(world):
    make(world.store, 1)
    make(world.store, 2)
    world.bridge.mode("notes.ingest", "fail:upstream")
    quiet(world)
    assert len(sent(world.bridge)) == 1


def test_poll_marks_organized_and_unknown(world):
    make(world.store, 1)
    make(world.store, 2)
    quiet(world)
    fake_notes_area.mark(world.bridge.state_dir, nid(1), "organized")
    notes = fake_notes_area.load(world.bridge.state_dir)
    del notes[nid(2)]
    fake_notes_area.save(world.bridge.state_dir, notes)
    quiet(world, 31)
    assert state_of(world, 1) == "organized"
    assert world.store.get(nid(2))["remote"]["error"] == "unknown to the assistant"


def test_route_hands_over_and_reports_errors(bridge):
    with serving(bridge=bridge) as served:
        record(served)
        assert served.http.get(f"{BASE}/state").json()["handoff"] == "on"
        bridge.mode("notes.ingest", "fail:lock")
        refused = act(served.http, "handoff", {"via": "click"})
        assert (refused.status, refused.json()["code"]) == (503, "lock")
        bridge.mode("notes.ingest", "ok")
        assert act(served.http, "handoff", {"now": "yes", "via": "click"}).status == 400
        done = act(served.http, "handoff", {"now": True, "via": "click"})
        assert done.status == 200 and done.json()["note"]["state"] == "handed-off"
        assert sent(bridge)[-1]["request"]["params"]["now"] is True
