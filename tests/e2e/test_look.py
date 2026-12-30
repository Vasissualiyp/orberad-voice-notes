"""Screenshots of every state, desktop and phone, light and dark, under test-results/voice-notes/.
The notes of the list are made on disk; nothing in them is anyone's."""

from __future__ import annotations

import re

import pytest
from agentctl_core.kernel.clock import SystemClock
from agentctl_core.testing import browser
from playwright.sync_api import expect

from actl_voice_notes.limits import from_settings
from actl_voice_notes.store import Store
from conftest import BRIDGE, NO_BRIDGE, ROOT, make, nid

from . import conftest as e2e

pytestmark = pytest.mark.e2e

SHOTS = ROOT / "test-results" / "voice-notes"
SIZES = {"desktop": browser.DESKTOP, "phone": browser.PHONE}
TEXT = (
    "The quick brown fox jumps over the lazy dog, and then it does so again to be sure.",
    "Second paragraph: a made-up sentence about a kettle, a window and the weather.",
)


def seed(home) -> None:
    """Notes in several states, written before the server starts."""
    root = home / "state" / "plugins" / "voice-notes" / "notes"
    store = Store(root, clock=SystemClock(), limits=from_settings({"min_free_gb": 0}, 10**6))
    make(store, 1, texts=TEXT, ms=61_000)
    store.meta(nid(1), title="The quick test lecture", topic="kettles")
    make(store, 2, texts=(TEXT[0], None), ms=30_000)
    make(store, 3, texts=(TEXT[1],), ms=12_000)
    store.meta(nid(3), hold=True)
    make(store, 4, texts=(TEXT[1],), ms=8_000)
    store.handed_off(nid(4), ref="", sha="0" * 64, version=1)


@pytest.fixture
def seeded(monkeypatch):
    real = e2e.configure

    def configure(home, speech, **options):
        real(home, speech, **options)
        seed(home)
        return home

    monkeypatch.setattr(e2e, "configure", configure)


def shot(n, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    wide = n.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert wide, f"{name} scrolls sideways"
    n.page.screenshot(path=SHOTS / f"{name}.png", animations="disabled")


def agents(n, size: str) -> None:
    """Go to another page inside the app, so that a running note goes on."""
    if size == "desktop":
        n.page.locator(".rail").get_by_role("link", name="Agents").click()
    else:
        n.page.locator(".ribbon").get_by_text("Fleet").click()
    n.page.locator(".card").first.wait_for()


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_page_in_every_state(notes, size, theme):
    tag = f"{size}-{theme}"
    with notes(size=SIZES[size], theme=theme) as n:
        n.open()
        expect(n.page.get_by_test_id("notes-empty")).to_be_visible()
        shot(n, f"empty-{tag}")
        n.record.focus()
        n.page.keyboard.press("Shift+Tab")
        n.page.keyboard.press("Tab")
        outline = n.record.evaluate("e => getComputedStyle(e).outlineStyle")
        assert outline != "none", "no focus ring on the record button"
        shot(n, f"focus-{tag}")
        n.record.click()
        expect(n.page.get_by_test_id("rec-pause")).to_be_visible()
        n.page.wait_for_timeout(1500)
        shot(n, f"recording-{tag}")
        agents(n, size)
        expect(n.page.get_by_test_id("rec-pill")).to_be_visible()
        shot(n, f"pill-elsewhere-{tag}")
        n.page.get_by_test_id("rec-pause").click()
        expect(n.page.get_by_test_id("rec-resume")).to_be_visible()
        shot(n, f"paused-{tag}")
        n.page.get_by_test_id("rec-stop").click()
        expect(n.page.get_by_test_id("rec-small")).to_be_visible()
        shot(n, f"small-button-{tag}")


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_list_and_a_note(notes, seeded, size, theme):
    tag = f"{size}-{theme}"
    with notes(size=SIZES[size], theme=theme, stt=False) as n:
        n.open()
        expect(n.rows).to_have_count(4)
        first = n.page.get_by_test_id("notes-filter-all").bounding_box()
        refresh = n.page.get_by_test_id("notes-refresh").bounding_box()
        assert refresh["y"] < first["y"] + first["height"], "refresh wraps under the filters"
        shot(n, f"list-stt-off-{tag}")
        n.rows.filter(has_text="The quick test lecture").click()
        expect(n.page.get_by_test_id("notes-transcript")).to_contain_text("kettle")
        shot(n, f"note-{tag}")
        n.page.get_by_test_id("notes-delete").scroll_into_view_if_needed()
        shot(n, f"note-actions-{tag}")
        n.page.get_by_test_id("notes-edit").click()
        expect(n.page.get_by_test_id("notes-save")).to_be_in_viewport(ratio=0.95)  # rounding
        shot(n, f"edit-{tag}")
        n.page.get_by_test_id("notes-cancel").click()
        n.page.get_by_test_id("notes-delete").click()
        shot(n, f"confirm-{tag}")
        n.page.get_by_role("button", name="Cancel").last.click()
        n.page.keyboard.press("Escape")
        n.rows.filter(has_text="failed").or_(n.rows.nth(2)).first.click()
        expect(n.detail).to_be_visible()


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_handoff_and_errors(notes, speech, tmp_path, size, theme):
    if BRIDGE is None:
        pytest.skip(NO_BRIDGE)
    from actl_command_bridge.testing import FakeBridge

    tag = f"{size}-{theme}"
    bridge = FakeBridge(tmp_path / "fake-bridge")
    bridge.area("notes", "fake_notes_area")
    with notes(size=SIZES[size], theme=theme, bridge=bridge, check=False) as n:
        n.note()
        shot(n, f"handoff-note-{tag}")
        bridge.mode("notes.ingest", "fail:upstream")
        n.page.get_by_test_id("notes-handoff").click()
        expect(n.page.get_by_test_id("notes-handoff-error")).to_be_visible()
        shot(n, f"handoff-error-{tag}")
        bridge.mode("notes.ingest", "ok")
        n.page.get_by_test_id("notes-handoff").click()
        expect(n.page.get_by_test_id("notes-detail-chip")).to_have_text("handed over")
        n.page.keyboard.press("Escape")
        shot(n, f"handed-over-{tag}")
        speech.reply("/v1/audio/transcriptions", status=402)
        n.take(3)
        expect(n.page.get_by_test_id("notes-paused")).to_be_visible(timeout=30_000)
        shot(n, f"paused-transcription-{tag}")


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_interrupted_note(notes, size, theme):
    with notes(size=SIZES[size], theme=theme) as n:
        n.open()
        n.record.click()
        n.page.wait_for_timeout(6500)
        n.page.reload()
        expect(n.page.get_by_test_id("rec-pill")).to_contain_text(re.compile("inter.?rupted", re.I))
        button = n.page.get_by_test_id("rec-resume")
        assert button.evaluate("e => e.scrollWidth <= e.clientWidth"), "Resume spills over"
        box = button.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= n.page.viewport_size["width"]
        shot(n, f"interrupted-{size}-{theme}")


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_insecure_page(notes, size):
    insecure = "Object.defineProperty(window, 'isSecureContext', {get: () => false});"
    with notes(size=SIZES[size], scripts=[insecure]) as n:
        n.open()
        shot(n, f"insecure-{size}-light")
