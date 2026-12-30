"""The Notes page: a note's sheet, edit, copy, export, play, delete, and who sees what."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from agentctl_core.auth.pairing import Pairing
from agentctl_core.kernel.paths import Paths
from agentctl_core.web.cmd import new_pairing
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def test_edit_copy_export(notes):
    with notes() as n:
        n.note()
        assert "?id=" in n.page.url
        n.page.get_by_test_id("notes-title").fill("The quick test note")
        n.page.get_by_test_id("notes-title").press("Enter")
        expect(n.page.locator(".sheet-title")).to_have_text("The quick test note")
        n.page.get_by_test_id("notes-edit").click()
        n.page.get_by_test_id("notes-textarea").fill("words of my own")
        n.page.get_by_test_id("notes-save").click()
        expect(n.page.get_by_test_id("notes-transcript")).to_have_text("words of my own")
        n.page.evaluate(
            "() => { navigator.clipboard.writeText = async (t) => { window.copied = t; }; }"
        )
        n.page.get_by_test_id("notes-copy").click()
        assert n.page.evaluate("window.copied") == "words of my own"
        with n.page.expect_download() as caught:
            n.page.get_by_test_id("notes-export").click()
        text = Path(caught.value.path()).read_text(encoding="utf-8")
        assert text.startswith("---\n") and "words of my own" in text
        n.page.reload()
        expect(n.page.get_by_test_id("notes-transcript")).to_have_text("words of my own")
        n.page.keyboard.press("Escape")
        expect(n.detail).to_have_count(0)
        assert "?id=" not in n.page.url


def test_play_retranscribe_and_delete(notes):
    with notes() as n:
        n.note()
        play = n.page.get_by_test_id("notes-play").first
        play.click()
        expect(play).to_have_attribute("aria-pressed", "true")
        play.click()
        expect(play).to_have_attribute("aria-pressed", "false")
        before = len(n.speech.requests)
        n.page.get_by_test_id("notes-retranscribe").click()
        n.page.get_by_role("button", name="Retranscribe").last.click()
        for _ in range(300):
            if len(n.speech.requests) > before:
                break
            n.page.wait_for_timeout(100)
        assert len(n.speech.requests) > before
        expect(n.page.get_by_test_id("notes-detail-chip")).to_have_text("ready", timeout=30_000)
        n.page.get_by_test_id("notes-delete").click()
        n.page.get_by_role("button", name="Delete").last.click()
        expect(n.rows).to_have_count(0)


def test_filters_and_footer_without_an_assistant(notes):
    with notes() as n:
        n.note()
        # without command-bridge nothing about handing over is shown
        expect(n.page.get_by_test_id("notes-handoff")).to_have_count(0)
        expect(n.page.get_by_test_id("notes-handoff-now")).to_have_count(0)
        expect(n.page.get_by_test_id("notes-footer")).to_have_count(0)
        n.page.keyboard.press("Escape")
        n.page.get_by_test_id("notes-filter-failed").click()
        expect(n.page.get_by_test_id("notes-empty")).to_have_text("No notes match this filter.")
        n.page.get_by_test_id("notes-filter-ready").click()
        expect(n.rows).to_have_count(1)
        expect(n.page.get_by_test_id("notes-where")).to_contain_text("computer that runs agentctl")
        expect(n.page.get_by_test_id("notes-storage")).to_contain_text(
            "audio kept on this server for 30 days"
        )


def test_a_fault_of_the_account_is_said_once_and_can_be_retried(notes, speech):
    speech.reply("/v1/audio/transcriptions", status=401)
    with notes() as n:
        n.open()
        n.take(3)
        banner = n.page.get_by_test_id("notes-paused")
        expect(banner).to_contain_text("refused the key", timeout=30_000)
        expect(n.page.get_by_text(re.compile("refused the key"))).to_have_count(1)
        speech.reply("/v1/audio/transcriptions")
        n.page.get_by_test_id("notes-try-now").click()
        expect(banner).to_have_count(0, timeout=30_000)
        n.ready()


def test_transcription_off_still_records(notes):
    with notes(stt=False) as n:
        n.open()
        expect(n.page.get_by_test_id("notes-stt-off")).to_contain_text("[plugins.voice] stt_url")
        n.take(3)
        expect(n.rows).to_have_count(1)
        expect(n.chip).to_contain_text("transcribing 0 of 1")


def test_insecure_page_disables_record(notes):
    insecure = "Object.defineProperty(window, 'isSecureContext', {get: () => false});"
    with notes(scripts=[insecure]) as n:
        n.open()
        expect(n.record).to_be_disabled()
        expect(n.page.get_by_test_id("notes-record-hint")).to_contain_text("only on HTTPS")
        n.page.locator(".rail").get_by_role("link", name="Agents").click()
        n.page.get_by_test_id("rec-small").click(force=True)  # aria-disabled
        expect(n.page.locator(".toast").first).to_contain_text("only on HTTPS")


def test_viewer_sees_no_notes(notes):
    with notes(check=False) as n:
        paths = Paths.from_env({"ACTL_HOME": str(n.home)})
        base = n.server.url.rstrip("/")
        answer = new_pairing(Pairing(paths), base, name="", role="viewer")["link"]
        context = n.page.context.browser.new_context()
        other = context.new_page()
        other.goto(answer)
        other.wait_for_url(re.compile("/app/"))
        other.goto(f"{n.server.url}app/x/voice-notes")
        expect(other.get_by_text("Notes are the owner's.")).to_be_visible()
        expect(other.get_by_test_id("notes-record")).to_have_count(0)
        expect(other.get_by_test_id("rec-small")).to_have_count(0)
