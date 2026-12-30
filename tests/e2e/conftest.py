"""Voice notes in a real Chromium: a server of core's, a pretend speech server and a pretend
microphone that plays a made-up sound."""

from __future__ import annotations

import contextlib
import io
import wave
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from orberad.testing import browser, plugins, web
from orberad_voice.testing import FakeSpeechServer, silence_wav, tone_wav
from playwright.sync_api import expect, sync_playwright

from conftest import BRIDGE, ROOT, VOICE

SPOKEN = "the quick test sentence"
STT_PATH = "/v1/audio/transcriptions"
RATE = 48000
API = "/api/x/voice-notes"

# what the page asks of the browser, so that a test can count it
_COUNT = """(() => {
  window.__notes = {locks: []};
  if (navigator.wakeLock) {
    const real = navigator.wakeLock.request.bind(navigator.wakeLock);
    navigator.wakeLock.request = async (kind) => {
      const lock = await real(kind).catch(() => new EventTarget());
      const entry = {released: false};
      window.__notes.locks.push(entry);
      const release = lock.release ? lock.release.bind(lock) : async () => {};
      lock.release = () => { entry.released = true; return release(); };
      return lock;
    };
  }
})();"""


def speech_wav() -> bytes:
    """Short tones of changing pitch: loud like talk, with no pause long enough to cut at, and not
    one steady tone that noise suppression would take away."""
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        for index, freq in enumerate((330, 520, 410, 610, 370, 480) * 4):
            for part in (tone_wav(0.35, freq, RATE), silence_wav(0.1, RATE)):
                with wave.open(io.BytesIO(part)) as source:
                    if not target.getnframes() and not index:
                        target.setparams(source.getparams())
                    target.writeframes(source.readframes(source.getnframes()))
    return out.getvalue()


@dataclass
class Notes:
    """One paired page on a running server."""

    page: Any
    server: Any
    speech: FakeSpeechServer
    watch: Any
    sent: list[Any] = field(default_factory=list)  # every POST of the page
    bridge: Any = None
    home: Path | None = None

    def open(self) -> None:
        self.page.goto(f"{self.server.url}app/x/voice-notes")
        self.page.get_by_test_id("notes-page").wait_for()
        expect(self.page.get_by_test_id("notes-storage")).to_be_visible()

    @property
    def record(self) -> Any:
        return self.page.get_by_test_id("notes-record")

    @property
    def rows(self) -> Any:
        return self.page.get_by_test_id("notes-row")

    @property
    def chip(self) -> Any:
        return self.page.get_by_test_id("notes-chip").first

    @property
    def detail(self) -> Any:
        return self.page.get_by_test_id("notes-detail")

    def until(self, expression: str) -> None:
        """Poll the page: its content security policy forbids `wait_for_function`."""
        for _ in range(200):
            if self.page.evaluate(expression):
                return
            self.page.wait_for_timeout(50)
        raise AssertionError(f"never true: {expression}")

    def segments(self) -> list[Any]:
        return [r for r in self.sent if "/segment?" in r.url]

    def numbers(self) -> list[int]:
        return [int(r.url.split("?n=")[1].split("&")[0]) for r in self.segments()]

    def take(self, seconds: float) -> None:
        """Record on the Notes page and stop."""
        self.record.click()
        expect(self.page.get_by_test_id("rec-pill")).to_be_visible()
        self.page.wait_for_timeout(seconds * 1000)
        self.record.click()

    def ready(self, count: int = 1) -> None:
        expect(self.rows).to_have_count(count, timeout=30_000)
        expect(self.chip).to_have_text("ready", timeout=30_000)

    def note(self, seconds: float = 3) -> None:
        """One finished, transcribed note, opened."""
        self.open()
        self.take(seconds)
        self.ready()
        self.rows.first.click()
        expect(self.page.get_by_test_id("notes-transcript")).to_contain_text(SPOKEN)


@pytest.fixture
def speech() -> Iterator[FakeSpeechServer]:
    with FakeSpeechServer() as server:
        yield server


def configure(home: Path, speech: FakeSpeechServer, *, stt: bool, bridge: Any) -> Path:
    """An ORBERAD_HOME that loads voice, this plugin and (with `bridge`) command-bridge."""
    trees = [VOICE, ROOT, *([BRIDGE] if bridge else [])]
    plugins.home_with(trees, home)
    config = home / "config"
    config.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines = ["[plugins.voice-notes]", "seg_seconds = 5", "min_free_gb = 0"]
    if stt:
        lines += ["[plugins.voice]", f'stt_url = "{speech.url_stt}"']
    (config / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if bridge:
        bridge.write_config(home)
    return home


@pytest.fixture
def notes(tmp_path: Path, speech: FakeSpeechServer) -> Iterator[Callable[..., Any]]:
    """`with notes() as n:` a paired page whose microphone hears `wav`."""
    runs = 0

    @contextlib.contextmanager
    def open_page(
        *,
        wav: bytes | None = None,
        size: dict[str, Any] = browser.DESKTOP,
        theme: str = "light",
        stt: bool = True,
        fixture: bool = True,
        bridge: Any = None,
        scripts: Sequence[str] = (),
        check: bool = True,
    ) -> Iterator[Notes]:
        nonlocal runs
        runs += 1
        home = configure(tmp_path / f"orberad{runs}", speech, stt=stt, bridge=bridge)
        heard = tmp_path / f"heard{runs}.wav"
        heard.write_bytes(wav or speech_wav())
        args = ("--fixture", "--seed", "0") if fixture else ()
        with (
            web.ServerProcess(*args, env={"ORBERAD_HOME": str(home)}) as server,
            sync_playwright() as p,
        ):
            chromium = p.chromium.launch(
                args=[
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    f"--use-file-for-fake-audio-capture={heard}",
                    "--autoplay-policy=no-user-gesture-required",
                ]
            )
            try:
                context = chromium.new_context(**size, color_scheme=theme, accept_downloads=True)
                context.set_default_timeout(15_000)
                context.grant_permissions(["microphone"], origin=server.url.rstrip("/"))
                page = context.new_page()
                watch = browser.watch_console(page)
                page.add_init_script(_COUNT)
                for script in scripts:
                    page.add_init_script(script)
                found = Notes(page, server, speech, watch, bridge=bridge, home=home)
                page.on("request", lambda r: r.method == "POST" and found.sent.append(r))
                browser.paired_page(server, page)
                yield found
                if check:
                    browser.assert_clean(watch)
            finally:
                chromium.close()

    yield open_page
