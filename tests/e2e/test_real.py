"""On a real server (no fixture backend): record, stop, the text appears; then with command-bridge
and its pretend program: hand over."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conftest import BRIDGE, NO_BRIDGE

from .conftest import SPOKEN

pytestmark = pytest.mark.e2e


def test_record_and_transcribe_on_a_real_server(notes):
    with notes(fixture=False) as n:
        n.note(seconds=6)
        expect(n.page.get_by_test_id("notes-handoff")).to_have_count(0)


def test_hand_over_on_a_real_server(notes, tmp_path):
    if BRIDGE is None:
        pytest.skip(NO_BRIDGE)
    from orberad_command_bridge.testing import FakeBridge

    bridge = FakeBridge(tmp_path / "fake-bridge")
    bridge.area("notes", "fake_notes_area")
    with notes(fixture=False, bridge=bridge) as n:
        n.note()
        expect(n.page.get_by_test_id("notes-footer")).to_contain_text("auto_handoff under")
        n.page.get_by_test_id("notes-handoff-now").click()
        expect(n.page.get_by_test_id("notes-detail-chip")).to_have_text("handed over")
        ingested = [c for c in bridge.calls() if c["verb"] == "notes.ingest"]
        assert len(ingested) == 1 and ingested[0]["request"]["params"]["now"] is True
        assert SPOKEN in ingested[0]["request"]["params"]["markdown"]
        n.page.keyboard.press("Escape")
        n.page.get_by_test_id("notes-filter-handed-over").click()
        expect(n.rows).to_have_count(1)
