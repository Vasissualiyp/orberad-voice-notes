from __future__ import annotations

import io
import json
import stat
import sys
import types

import pytest
from orberad.cli import main
from orberad.kernel.boot import boot
from orberad.kernel.clock import FakeClock
from orberad.kernel.config import Config
from orberad.kernel.contrib import CliCommand
from orberad.kernel.corepoints import CorePoints
from orberad.kernel.paths import Paths

from conftest import limits, make, nid
from orberad_voice_notes.cli import COMMAND
from orberad_voice_notes.store import Store


class Declared:
    """The command as the plugin declares it, without the rest of the plugin."""

    id = owner = "voice-notes"

    def register(self, api):
        target = "orberad_voice_notes.cli:COMMAND"
        item = CliCommand("voice-notes", "voice notes", target, inside_agent="refuse")
        api.points.contribute("core.cli", item)


class HandoffError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind, self.message = kind, message


class FakeHandoff:
    """Stands for handoff.py: the adapter to the connected assistant."""

    state_now = "off"
    fail = None
    calls: list

    def __init__(self, client, *, clock):
        pass

    def state(self):
        return type(self).state_now

    def receives(self):
        return type(self).state_now in ("on", "unreachable")

    def ingest(self, note, text, *, now):
        type(self).calls.append((note["id"], text, now))
        if type(self).fail:
            raise HandoffError(type(self).fail, "the program said no")
        return {"id": note["id"], "state": "queued", "version": note["hv"] + 1}


@pytest.fixture(autouse=True)
def handoff(monkeypatch):
    module = types.ModuleType("orberad_voice_notes.handoff")
    module.Handoff, module.HandoffError = FakeHandoff, HandoffError
    FakeHandoff.state_now, FakeHandoff.fail, FakeHandoff.calls = "off", None, []
    monkeypatch.setitem(sys.modules, "orberad_voice_notes.handoff", module)
    return FakeHandoff


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def booted(clock):
    paths = Paths.from_env()
    return boot([CorePoints(), Declared()], paths=paths, config=Config(), clock=clock)


@pytest.fixture
def store(booted, clock):
    root = booted.paths.plugin_state_dir / "voice-notes" / "notes"
    return Store(root, clock=clock, limits=limits())


@pytest.fixture
def orberad(booted, capsys):
    """(exit status, stdout, stderr) of `orberad voice-notes ...` as a person."""
    parser_class = main.Parser

    def run(*argv, as_json=False):
        parser = parser_class(prog="orberad voice-notes")
        COMMAND.configure(parser)
        args = parser.parse_args(list(argv))
        args.json, args.booted = as_json, booted
        out = io.StringIO()
        status = COMMAND.run(args, out)
        return status, out.getvalue(), capsys.readouterr().err

    return run


def test_ls_show_usage(store, orberad):
    assert orberad("ls")[:2] == (0, "no notes\n")
    make(store)
    store.meta(nid(1), title="bell \x07\x1b[31m")
    status, out, _ = orberad("ls", as_json=True)
    assert status == 0 and json.loads(out)["notes"][0]["id"] == nid(1)
    human = orberad("ls", "-n", "1")[1]
    assert nid(1) in human and "\x1b" not in human and "\x07" not in human
    assert orberad("ls", "--state", "failed")[1] == "no notes\n"
    assert orberad("show", nid(1))[1] == "the quick test sentence\n"
    shown = json.loads(orberad("show", nid(1), as_json=True)[1])
    assert shown["transcript"] == "the quick test sentence" and shown["note"]["ok"] == 1
    assert json.loads(orberad("usage", as_json=True)[1])["bytes"] == 2000


def test_export(store, orberad, tmp_path):
    make(store)
    status, out, _ = orberad("export", nid(1))
    assert status == 0 and out.startswith("---\nsource: orberad-voice-notes\n")
    target = tmp_path / "note.md"
    target.write_text("old")
    target.chmod(0o644)
    assert orberad("export", nid(1), "-o", str(target))[0] == 0
    assert target.read_text() == out
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert orberad("export", nid(1), "-o", str(tmp_path / "no" / "x"))[0] == 1


def test_changes_and_exit_codes(store, orberad):
    make(store, texts=("a", None))
    assert orberad("skip-failed", nid(1))[0] == 0
    assert orberad("retranscribe", nid(1))[0] == 3
    assert orberad("retranscribe", nid(1), "--yes", as_json=True)[0] == 0
    assert store.get(nid(1))["state"] == "transcribing"
    status, _, err = orberad("handoff", nid(1), as_json=True)
    assert status == 5 and json.loads(err)["code"] == "not_ready"
    assert orberad("delete", nid(1))[0] == 3 and store.count() == 1
    assert orberad("delete", nid(1), "--yes")[0] == 0 and store.count() == 0
    assert orberad("show", nid(1))[0] == 4


def test_handoff(store, orberad, handoff):
    make(store)
    assert orberad("handoff", nid(1))[0] == 3 and handoff.calls == []
    handoff.state_now, handoff.fail = "on", "usage"
    assert orberad("handoff", nid(1))[0] == 1
    assert store.get(nid(1))["handoff_error"]["kind"] == "usage"
    handoff.fail = None
    status, out, _ = orberad("handoff", nid(1), "--now", as_json=True)
    row = json.loads(out)
    assert status == 0 and row["state"] == "handed-off" and row["handoff"]["version"] == 1
    assert len(row["handoff"]["sha"]) == 64 and row["handoff_error"] is None
    assert handoff.calls[-1] == (nid(1), "the quick test sentence", True)


def test_a_note_edited_while_handed_over_is_not_marked(store, orberad, handoff, monkeypatch):
    make(store)
    handoff.state_now = "on"

    def ingest(self, note, text, *, now):
        store.edit(nid(1), "newer", note["rev"])
        return {"id": note["id"], "state": "queued", "version": 1}

    monkeypatch.setattr(handoff, "ingest", ingest)
    assert orberad("handoff", nid(1))[0] == 5
    assert store.get(nid(1))["state"] == "transcribed"


def test_gc(store, orberad, clock, handoff):
    make(store)
    clock.advance(31 * 86400)
    status, out, _ = orberad("gc", "--older-than", "30d", "--dry-run", as_json=True)
    assert status == 0 and json.loads(out) == {"removed": [nid(1)]}
    assert store.get(nid(1))["audio_gone"] is False
    handoff.state_now = "on"
    assert json.loads(orberad("gc", as_json=True)[1]) == {"removed": []}
    handoff.state_now = "unreachable"  # configured, but it cannot be asked just now
    assert json.loads(orberad("gc", as_json=True)[1]) == {"removed": []}
    handoff.state_now = "off"
    assert json.loads(orberad("gc", "--older-than", "40d", as_json=True)[1]) == {"removed": []}
    assert json.loads(orberad("gc", as_json=True)[1]) == {"removed": [nid(1)]}
    assert store.get(nid(1))["audio_gone"] is True


def test_refused_inside_an_agent(store, booted, monkeypatch):
    make(store)
    monkeypatch.setenv("ORBERAD_AGENT", "abcde")
    out, err = io.StringIO(), io.StringIO()
    assert main.run(["voice-notes", "ls", "--json"], booted, out, err) == 3
    assert json.loads(err.getvalue())["code"] == "inside_agent" and out.getvalue() == ""
