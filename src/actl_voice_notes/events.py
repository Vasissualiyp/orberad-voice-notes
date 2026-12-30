"""The one bus event of the plugin: something changed. It carries counts, never ids or text."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from agentctl_core.kernel.types import Event

NAME = "voice-notes.changed"


class Publisher:
    """Call it after every change of the store."""

    def __init__(self, bus: Any) -> None:
        self._bus = bus
        self._rev = 0
        self._lock = threading.Lock()
        #: Set once the worker exists: returns its status.
        self.status: Callable[[], dict[str, Any]] | None = None

    def __call__(self) -> None:
        found = self.status() if self.status else {}
        worker = {"state": found.get("state", "idle"), "queued": found.get("queued", 0)}
        with self._lock:
            self._rev += 1
            data = {"rev": self._rev, "worker": worker}
            self._bus.publish(Event(NAME, data, origin="plugin:voice-notes"))


def publisher(api: Any) -> Publisher:
    return Publisher(api.bus)
