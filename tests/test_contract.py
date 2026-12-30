"""Core booted with the plugin tree, the settings on a real server and the command line."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from orberad.testing import plugins, web
from orberad.web.bodies import BodyReader
from orberad.web.http import HttpError

from conftest import BRIDGE, NO_BRIDGE, ROOT, VOICE, make, nid
from orberad_voice_notes import STATIC, VoiceNotes
from orberad_voice_notes.limits import from_settings
from orberad_voice_notes.store import Store

TREES = [VOICE, ROOT]
WITH_BRIDGE = [VOICE, ROOT, *([BRIDGE] if BRIDGE else [])]


def home(trees=TREES) -> Path:
    return plugins.home_with(trees, Path(os.environ["ORBERAD_HOME"]))


def test_boots_with_voice():
    booted = plugins.boot_with(TREES)
    assert plugins.report_of(booted, "voice-notes").status == "ok", booted.report
    points = booted.points
    routes = [r for r in points.items("core.routes") if "voice-notes" in r.path]
    assert len(routes) == 15
    assert all(r.path.startswith("/api/x/voice-notes/") for r in routes)
    assert "voice-notes.worker" in [w.id for w in points.items("core.workers")]
    schemas = [(s.owner, s.scope) for s in points.items("core.settings")]
    assert ("voice-notes", "server") in schemas
    bundle = next(a for a in points.items("core.assets") if a.owner == "voice-notes")
    assert bundle.entries == ("index.js",) and bundle.permissions == ("microphone",)
    command = next(c for c in points.items("core.cli") if c.name == "voice-notes")
    assert command.inside_agent == "refuse"
    # a trial boot runs register and on_ready: nothing may appear on disk
    assert not (booted.paths.plugin_state_dir / "voice-notes").exists()


def test_boots_with_the_bridge():
    if BRIDGE is None:
        pytest.skip(NO_BRIDGE)
    booted = plugins.boot_with(WITH_BRIDGE)
    for owner in ("voice-notes", "command-bridge"):
        assert plugins.report_of(booted, owner).status == "ok", booted.report


def test_is_skipped_without_voice():
    with web.InProcessServer([VoiceNotes()]) as server:
        entry = next(e for e in server.booted.report if e.owner == "voice-notes")
        assert entry.status == "skipped" and "requires voice" in entry.reason


def test_the_asset_entry_exists():
    assert (STATIC / "index.js").is_file()
    assert (STATIC / "voice-notes.css").is_file()


@pytest.mark.parametrize("args", [(), ("--fixture",)], ids=["real", "fixture"])
def test_only_the_config_file_turns_on_automatic_handoff(args):
    with web.ServerProcess(*args, env={"ORBERAD_HOME": str(home())}) as server:
        session = web.pair(server.url, server.pair_link)
        body = {"owner": "voice-notes", "values": {"auto_handoff": True}}
        refused = session.post("/api/settings", body)
        assert refused.status == 400, refused.body
        assert "config file" in refused.json()["error"]
        body = {"owner": "voice-notes", "values": {"keep_audio_days": 7}}
        assert session.post("/api/settings", body).status == 200
        state = session.get("/api/x/voice-notes/state").json()
        assert state["auto_handoff"] is False and state["handoff"] == "off"


def orberad(*args: str) -> subprocess.CompletedProcess[str]:
    """The real command line, as a person runs it (the tests may run inside an agent)."""
    command = [sys.executable, "-P", "-c", web.PERSON, "voice-notes", *args]
    return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)


def stored_note() -> None:
    root = Path(os.environ["ORBERAD_HOME"]) / "state" / "plugins" / "voice-notes" / "notes"
    from orberad.kernel.clock import SystemClock

    make(Store(root, clock=SystemClock(), limits=from_settings({"min_free_gb": 0}, 10**6)))


def test_the_command_line():
    home()
    stored_note()
    listed = orberad("ls", "--json")
    assert listed.returncode == 0, listed.stderr
    assert [n["id"] for n in json.loads(listed.stdout)["notes"]] == [nid(1)]
    refused = orberad("handoff", nid(1))
    assert refused.returncode == 3 and "off" in refused.stderr


def test_the_command_line_hands_over_through_the_bridge(tmp_path):
    if BRIDGE is None:
        pytest.skip(NO_BRIDGE)
    from orberad_command_bridge.testing import FakeBridge

    bridge = FakeBridge(tmp_path / "fake-bridge")
    bridge.area("notes", "fake_notes_area")
    bridge.write_config(home(WITH_BRIDGE))
    stored_note()
    done = orberad("handoff", nid(1), "--json")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["state"] == "handed-off"
    assert [c["verb"] for c in bridge.calls()][-1] == "notes.ingest"


def test_what_core_answers_when_an_upload_breaks_off():
    """static/logic/noteslogic.js tries again on just this answer; any other 400 drops the part."""

    async def receive():
        return messages.pop(0)

    messages = [
        {"type": "http.request", "body": b"half", "more_body": True},
        {"type": "http.disconnect"},
    ]
    with pytest.raises(HttpError) as refused:
        asyncio.run(BodyReader(receive, limit=100, timeout=5).read())
    said = (refused.value.status, refused.value.code, str(refused.value))
    assert said == (400, "bad_request", "the client went away")
    page = (STATIC / "logic/noteslogic.js").read_text(encoding="utf-8")
    assert "code === 'bad_request' && message === 'the client went away'" in page
