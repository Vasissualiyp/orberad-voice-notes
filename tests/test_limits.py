from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import limits
from orberad_voice_notes.limits import check_space, from_settings
from orberad_voice_notes.store import NoteError


def test_from_settings():
    default = from_settings({}, 8_000_000)
    assert default.max_bytes_total == 5 * 10**9 and default.min_free_bytes == 10**9
    assert (default.max_notes, default.max_open, default.seg_max_bytes) == (2000, 3, 8_000_000)
    small = from_settings({"max_gb": 0.000001, "max_notes": 10, "max_open": 1}, 5)
    assert (small.max_bytes_total, small.max_notes, small.max_open) == (1000, 10, 1)
    odd = from_settings({"max_gb": "much", "min_free_gb": float("nan"), "max_open": True}, 5)
    assert (odd.max_bytes_total, odd.min_free_bytes, odd.max_open) == (5 * 10**9, 10**9, 3)


@pytest.mark.parametrize(
    ("used", "free", "fits"),
    [(0, 10_000, True), (900, 10_000, True), (901, 10_000, False), (0, 599, False)],
)
def test_check_space(tmp_path, used, free, fits):
    bounds = limits(max_bytes_total=1000, min_free_bytes=500)

    def usage(path):
        assert path == tmp_path  # the store is not there yet
        return SimpleNamespace(free=free)

    def check():
        check_space(tmp_path / "a" / "b", used, 100, bounds, disk_usage=usage)

    if fits:
        check()
    else:
        with pytest.raises(NoteError) as raised:
            check()
        assert (raised.value.code, raised.value.status) == ("storage_full", 507)
