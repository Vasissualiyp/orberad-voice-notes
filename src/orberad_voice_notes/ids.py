"""Note ids: the client's local date and six random hex digits."""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable

ID_RE = re.compile(r"^\d{8}-[0-9a-f]{6}$")


def valid(nid: object) -> bool:
    """A whole-string match: `$` alone would also let a trailing newline through."""
    return isinstance(nid, str) and ID_RE.fullmatch(nid) is not None


def new_id(now: float, rand: Callable[[int], str] = secrets.token_hex) -> str:
    """Server-side fallback for a client that brings no id (local date)."""
    return f"{time.strftime('%Y%m%d', time.localtime(now))}-{rand(3)}"
