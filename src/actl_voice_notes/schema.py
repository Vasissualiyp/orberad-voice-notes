"""The settings of `[plugins.voice-notes]`.

`auto_handoff` sends private text to a program without anyone pressing a button, so only the
config file sets it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "seg_seconds": {
            "title": "Segment length (seconds)",
            "type": "integer",
            "default": 60,
            "minimum": 5,
            "maximum": 120,
            "description": "Longest segment; cuts happen at a pause before it.",
        },
        "auto_handoff": {
            "title": "Automatic handoff",
            "x-file-only": True,
            "type": "boolean",
            "default": False,
            "description": "Hand transcribed notes to the connected assistant by themselves.",
        },
        "handoff_minutes": {
            "title": "Quiet minutes before handoff",
            "type": "integer",
            "default": 10,
            "minimum": 1,
            "maximum": 1440,
            "description": "Quiet minutes before an automatic handoff.",
        },
        "keep_audio_days": {
            "title": "Keep audio (days)",
            "type": "integer",
            "default": 30,
            "minimum": 0,
            "maximum": 3650,
            "description": "Days audio is kept after a note is done; 0 keeps it forever.",
        },
        "keep_notes_days": {
            "title": "Keep notes (days)",
            "type": "integer",
            "default": 0,
            "minimum": 0,
            "maximum": 36500,
            "description": "Days a done note is kept; 0 keeps notes forever.",
        },
        "max_gb": {
            "title": "Audio storage limit (GB)",
            "type": "number",
            "default": 5,
            "minimum": 0.1,
            "maximum": 1000,
            "description": "Audio of all notes together.",
        },
        "min_free_gb": {
            "title": "Free disk to leave (GB)",
            "type": "number",
            "default": 1,
            "minimum": 0,
            "maximum": 1000,
            "description": "Refuse uploads when the disk has less free space.",
        },
        "max_notes": {
            "title": "Most notes",
            "type": "integer",
            "default": 2000,
            "minimum": 10,
            "maximum": 100000,
        },
        "max_open": {
            "title": "Unfinished notes at once",
            "type": "integer",
            "default": 3,
            "minimum": 1,
            "maximum": 10,
            "description": "Unfinished notes at once.",
        },
    },
}
# api.settings is read once at start: the Settings page says that a change needs a restart
for _spec in SCHEMA["properties"].values():
    _spec["x-restart"] = True


def value(settings: Mapping[str, Any], key: str) -> Any:
    """The configured value, or the default when it is absent or of the wrong type.

    The config file is not checked against the schema, so a wrong type must not reach the code.
    """
    spec = SCHEMA["properties"][key]
    found = settings.get(key, spec["default"])
    if spec["type"] == "boolean":
        return found if isinstance(found, bool) else spec["default"]
    numbers = int if spec["type"] == "integer" else (int, float)
    if isinstance(found, bool) or not isinstance(found, numbers):
        return spec["default"]
    return found
