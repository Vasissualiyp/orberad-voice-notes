"""Voice notes: record voice notes and lectures in the browser and keep them as text."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from orberad.kernel.contrib import (
    AssetBundle,
    CliCommand,
    RateCategory,
    SettingsSchema,
    SseEvent,
    Worker,
)

from orberad_voice_notes import events, limits, routes
from orberad_voice_notes.handoff import Handoff
from orberad_voice_notes.schema import SCHEMA
from orberad_voice_notes.store import Store
from orberad_voice_notes.worker import TranscribeWorker

RATES = {routes.RATE: 60, routes.RATE_SEGMENT: 120}
STATIC = Path(__file__).resolve().parent / "static"


def asset_bundle() -> AssetBundle:
    """The page's files; the page may use the microphone."""
    return AssetBundle(
        "voice-notes",
        str(STATIC),
        entries=("index.js",),
        surface="app",
        css=("voice-notes.css", "recorder.css"),
        permissions=("microphone",),
    )


class VoiceNotes:
    id = "voice-notes"
    owner = "voice-notes"
    requires: tuple[str, ...] = ("voice",)
    optional: tuple[str, ...] = ("command-bridge",)
    #: What routes and worker share; filled further when core has booted.
    runtime: routes.Runtime

    def register(self, api: Any) -> None:
        publisher = events.publisher(api)
        runtime = self.runtime = routes.Runtime(
            store=None,  # type: ignore[arg-type]  # needs voice's segment limit: on_ready
            settings=api.settings,
            clock=api.clock,
            publish=publisher,
        )
        for route in routes.build(runtime):
            api.points.contribute("core.routes", route)
        api.points.contribute("core.settings", SettingsSchema("voice-notes", "server", SCHEMA))
        for name, per_minute in RATES.items():
            api.points.contribute("core.rate_limits", RateCategory(name, per_minute))
        api.points.contribute("core.sse_events", SseEvent(events.NAME, scope="all"))

        def work(stop: threading.Event) -> None:
            runtime.worker.loop(stop)  # made once core has booted

        api.points.contribute("core.workers", Worker("voice-notes.worker", run=work, every=None))
        api.points.contribute(
            "core.cli",
            CliCommand(
                "voice-notes",
                "voice notes of this machine",
                "orberad_voice_notes.cli:COMMAND",
                inside_agent="refuse",
            ),
        )
        api.points.contribute("core.assets", asset_bundle())

        def ready(booted: Any) -> None:
            runtime.stt = booted.services.require("voice.stt", ">=1,<2")
            runtime.store = Store(
                api.paths.plugin_state_dir / "voice-notes" / "notes",
                clock=api.clock,
                limits=limits.from_settings(api.settings, runtime.stt.status().max_bytes),
            )
            client = booted.services.get("command-bridge.client", ">=1,<2")
            runtime.handoff = Handoff(client, clock=api.clock)
            runtime.worker = TranscribeWorker(runtime, state=api.store("worker"))
            publisher.status = runtime.worker.status

        api.on_ready(ready)


contributor = VoiceNotes()
