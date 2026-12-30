"""No title, transcript or audio reaches the audit log, the journal, the event stream or a log."""

from __future__ import annotations

import logging
from pathlib import Path

from agentctl_core.web.routes.contrib import ApiRoutes
from agentctl_core.web.sse import Hub

from conftest import audio
from test_routes import BASE, NOTE, act, create, serving, upload

SRC = Path(__file__).resolve().parents[1] / "src" / "actl_voice_notes"
TITLE, TEXT, MARK = "a private heading", "a private remark", "private-audio-mark"


class Backend:
    epoch = "a1b2c3"

    def subscribe(self, fn):
        return lambda: None

    def now(self):
        return 0.0


def next_frame(stream) -> str:
    """The stream up to the end of the next `x.voice-notes.changed` frame."""
    seen, inside = "", False
    while True:
        line = stream.readline().decode()
        assert line, "the stream ended"
        seen += line
        inside = inside or line == "event: x.voice-notes.changed\n"
        if inside and line == "\n":
            return seen


def test_nothing_private_leaves_the_store(caplog):
    caplog.set_level(logging.DEBUG)
    logger = logging.getLogger("actl")
    before = logger.level
    logger.addHandler(caplog.handler)
    logger.setLevel(logging.DEBUG)
    try:
        with serving(extra=[ApiRoutes()], backend=Backend(), hub=Hub) as world:
            stream = world.server.session().stream("/api/events")
            create(world.http)
            upload(world.http, data=audio()[:1000] + MARK.encode() + audio()[:1000])
            act(world.http, "finish")
            assert world.runtime.worker.step() == "done"
            assert act(world.http, "meta", {"title": TITLE}).status == 200
            assert act(world.http, "edit", {"text": TEXT, "expect_rev": 0}).status == 409
            rev = world.http.get(f"{BASE}/notes/{NOTE}").json()["note"]["rev"]
            assert act(world.http, "edit", {"text": TEXT, "expect_rev": rev}).status == 200
            frames = next_frame(stream)
            stream.connection.close()
            state = world.runtime.store.root.parents[2]
    finally:
        logger.removeHandler(caplog.handler)
        logger.setLevel(before)
    audit = (state / "auth" / "audit.jsonl").read_text()
    assert "voice-notes.edit" in audit and "voice-notes.meta" in audit
    journal = "".join(p.read_text() for p in state.rglob("journal/**/*") if p.is_file())
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for where in (audit, journal, frames, logged):
        for private in (TITLE, TEXT, MARK, world.stt.text):
            assert private not in where


def test_no_print_outside_the_command_line():
    for path in SRC.glob("*.py"):
        if path.name != "cli.py":
            assert "print(" not in path.read_text(), path.name
