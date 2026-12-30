"""How much the notes may use, and what a person may write into their fields."""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentctl_core.kernel import text

GB = 1_000_000_000
MAX_NAME = 200


@dataclass(frozen=True)
class Limits:
    max_bytes_total: int
    min_free_bytes: int
    max_notes: int
    max_open: int
    seg_max_bytes: int


def _number(settings: Mapping[str, Any], key: str, default: float) -> float:
    """A config file is not checked against the schema: anything unusable means the default."""
    value = settings.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return value if math.isfinite(value) and value >= 0 else default


def from_settings(settings: Mapping[str, Any], seg_max_bytes: int) -> Limits:
    return Limits(
        max_bytes_total=int(_number(settings, "max_gb", 5) * GB),
        min_free_bytes=int(_number(settings, "min_free_gb", 1) * GB),
        max_notes=int(_number(settings, "max_notes", 2000)),
        max_open=int(_number(settings, "max_open", 3)),
        seg_max_bytes=seg_max_bytes,
    )


def existing(path: Path) -> Path:
    """`path` or its nearest parent that is there (the store is made on first use)."""
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def check_space(
    store_root: Path,
    used: int,
    adding: int,
    limits: Limits,
    *,
    disk_usage: Callable[[Path], Any] = shutil.disk_usage,
) -> None:
    from actl_voice_notes.store import NoteError

    full = used + adding > limits.max_bytes_total
    if full or disk_usage(existing(store_root)).free - adding < limits.min_free_bytes:
        raise NoteError("storage_full", "notes storage is full", 507)


def clean_meta(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of a note a person may set, checked; ValueError says what is wrong."""
    unknown = sorted(set(fields) - {"title", "topic", "kind", "hold"})
    if unknown:
        raise ValueError(f"unknown field {unknown[0]}")
    cleaned = dict(fields)
    for key in cleaned.keys() & {"title", "topic"}:
        value = cleaned[key]
        if not isinstance(value, str) or len(value) > MAX_NAME:
            raise ValueError(f"bad {key}")
        cleaned[key] = text.one_line(value, MAX_NAME)
    if cleaned.get("kind", "dictation") not in ("dictation", "lecture"):
        raise ValueError("unknown kind")
    if not isinstance(cleaned.get("hold", False), bool):
        raise ValueError("hold must be true or false")
    return cleaned
