"""Recording in the browser: segments, queue, wake lock, offline, reload, silence, navigation."""

from __future__ import annotations

import re

import pytest
from orberad_voice.testing import silence_wav
from playwright.sync_api import expect

from .conftest import SPOKEN

pytestmark = pytest.mark.e2e


def test_record_12s_uploads_segments_in_order_and_transcribes(notes):
    with notes() as n:
        n.open()
        n.take(12)
        n.ready()
        assert len(n.numbers()) >= 2
        assert n.numbers() == list(range(1, len(n.numbers()) + 1))
        heard = n.speech.requests
        assert len(heard) == len(n.numbers())
        assert all(r["fields"]["file"].startswith(b"\x1aE\xdf\xa3") for r in heard)
        n.rows.first.click()
        expect(n.page.get_by_test_id("notes-transcript")).to_contain_text(SPOKEN)


def test_wake_lock_requested_and_released(notes):
    with notes() as n:
        n.open()
        n.record.click()
        n.until("window.__notes.locks.length === 1")
        assert not n.page.evaluate("window.__notes.locks[0].released")
        n.page.wait_for_timeout(1500)
        n.page.get_by_test_id("rec-stop").click()
        n.until("window.__notes.locks[0].released")
        n.ready()


def test_offline_segments_wait_then_upload(notes):
    with notes(check=False) as n:
        n.open()
        n.record.click()
        n.page.wait_for_timeout(2000)
        n.page.context.set_offline(True)
        expect(n.page.get_by_test_id("rec-queue")).to_contain_text("to upload", timeout=15_000)
        n.page.wait_for_timeout(5000)
        before = len(n.segments())
        n.page.context.set_offline(False)
        n.page.wait_for_timeout(1000)
        n.page.get_by_test_id("rec-stop").click()
        n.ready()
        # offline the page tries nothing; what arrived is every segment once, in order
        assert before == 0
        assert n.numbers() == list(range(1, len(n.numbers()) + 1)) and len(n.numbers()) >= 2


def test_reload_mid_recording_offers_resume_and_finish(notes):
    with notes() as n:
        n.open()
        n.record.click()
        n.page.wait_for_timeout(6500)
        n.page.reload()
        pill = n.page.get_by_test_id("rec-pill")
        expect(pill).to_contain_text(re.compile("Inter.?rupted"))
        n.page.get_by_test_id("rec-resume").click()
        expect(n.page.get_by_test_id("rec-pause")).to_be_visible()
        n.page.wait_for_timeout(1500)
        n.page.reload()
        n.page.get_by_test_id("rec-finish").click()
        n.open()
        n.ready()
        numbers = n.numbers()
        assert numbers == sorted(set(numbers))


def test_silence_is_not_uploaded(notes):
    with notes(wav=silence_wav(8, 48000)) as n:
        n.watch.allow("409")
        n.open()
        n.take(7)
        expect(n.page.get_by_text("No speech heard")).to_be_visible()
        expect(n.rows).to_have_count(0)
        expect(n.page.get_by_test_id("notes-empty")).to_be_visible()
        assert n.segments() == []


def test_recording_survives_navigation_and_the_pill_is_everywhere(notes):
    with notes() as n:
        n.open()
        n.record.click()
        expect(n.page.get_by_test_id("rec-pause")).to_be_visible()
        n.page.locator(".rail").get_by_role("link", name="Agents").click()
        pill = n.page.get_by_test_id("rec-pill")
        expect(pill).to_be_visible()
        n.page.wait_for_timeout(2000)
        n.page.get_by_test_id("rec-pause").click()
        frozen = n.page.get_by_test_id("rec-time").inner_text()
        n.page.wait_for_timeout(1500)
        assert n.page.get_by_test_id("rec-time").inner_text() == frozen
        n.page.get_by_test_id("rec-resume").click()
        n.page.wait_for_timeout(1500)
        n.page.get_by_test_id("rec-stop").click()
        expect(pill).to_be_hidden()
        expect(n.page.get_by_test_id("rec-small")).to_be_visible()
        n.open()
        n.ready()
        expect(n.page.get_by_test_id("rec-small")).to_be_hidden()


def test_palette_commands_record_and_stop(notes):
    with notes() as n:
        n.open()
        for word in ("record note", "stop recording"):
            n.page.keyboard.press(":")
            expect(n.page.get_by_role("combobox", name="Command")).to_be_focused()
            n.page.keyboard.type(word)
            n.page.keyboard.press("Enter")
            if word == "record note":
                expect(n.page.get_by_test_id("rec-pause")).to_be_visible()
                n.page.wait_for_timeout(1500)
        n.ready()


def test_a_second_tab_does_not_offer_the_note_the_first_records(notes):
    """Its Finish would make the server refuse the first tab's later parts."""
    with notes() as n:
        n.open()
        n.record.click()
        n.page.wait_for_timeout(6500)  # past the first cut: the note is stored as running
        other = n.page.context.new_page()
        other.on("request", lambda r: r.method == "POST" and n.sent.append(r))
        other.goto(f"{n.server.url}app/x/voice-notes")
        other.get_by_test_id("notes-page").wait_for()
        other.wait_for_timeout(1500)
        expect(other.get_by_test_id("rec-resume")).to_have_count(0)
        expect(other.get_by_test_id("rec-finish")).to_have_count(0)
        n.page.wait_for_timeout(5000)
        n.page.bring_to_front()
        n.record.click()
        n.ready()
        assert not [r for r in n.sent if r.url.endswith("/finish") and r.frame.page == other]
        numbers = sorted(set(n.numbers()))
        assert len(numbers) >= 2 and numbers == list(range(1, len(numbers) + 1))
        assert len(n.speech.requests) == len(numbers)
        other.close()
