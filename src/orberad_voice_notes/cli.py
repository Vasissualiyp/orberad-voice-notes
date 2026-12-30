"""`orberad voice-notes`: the notes stored on this machine."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import stat
import sys
from collections.abc import Mapping
from typing import Any, TextIO

from orberad.kernel.store import JsonStore

from orberad_voice_notes import limits, markdown, retention, rows
from orberad_voice_notes.store import DONE_STATES, NoteError, Store

SEG_MAX_BYTES = 8_000_000  # the command line never uploads; the server takes voice's limit
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
EXIT_REFUSED, EXIT_NOT_FOUND, EXIT_CONFLICT = 3, 4, 5
# Titles and transcripts come from outside: nothing in them may drive the terminal.
_CONTROLS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _age(value: str) -> int:
    match = re.fullmatch(r"(\d+)([smhdw])", value)
    if not match or int(match.group(1)) == 0:
        raise argparse.ArgumentTypeError("give an age like 30d or 12h")
    return int(match.group(1)) * UNITS[match.group(2)]


def _positive(value: str) -> int:
    if not value.isdigit() or int(value) == 0:
        raise argparse.ArgumentTypeError("give a number above 0")
    return int(value)


def _safe(value: str) -> str:
    return _CONTROLS.sub("", value)


def _settings(booted: Any) -> Mapping[str, Any]:
    """[plugins.voice-notes] overlaid with what was changed in the UI."""
    values = dict(booted.config.section("plugins.voice-notes"))
    changed = JsonStore(booted.paths.state_dir / "settings.json").read().get("items")
    mine = changed.get("voice-notes") if isinstance(changed, dict) else None
    return {**values, **(mine if isinstance(mine, dict) else {})}


def _store(booted: Any) -> Store:
    root = booted.paths.plugin_state_dir / "voice-notes" / "notes"
    found = limits.from_settings(_settings(booted), SEG_MAX_BYTES)
    return Store(root, clock=booted.clock, limits=found)


def _handoff(booted: Any) -> tuple[Any, Any]:
    """(the handoff module, an adapter for this process)."""
    module = importlib.import_module("orberad_voice_notes.handoff")
    client = booted.services.get("command-bridge.client", ">=1,<2")
    return module, module.Handoff(client, clock=booted.clock)


def _row(note: dict) -> dict:
    return rows.row(note, edited=note["edited"])


def _line(row: dict) -> str:
    return f"{row['id']}  {row['kind']:9}  {row['state']:12}  {_safe(row['title'])}".rstrip()


def _emit(args: Any, out: TextIO, data: Any, human: str) -> int:
    out.write(json.dumps(data, ensure_ascii=False) + "\n" if args.json else human + "\n")
    return 0


def _fail(args: Any, code: str, message: str, status: int) -> int:
    line = json.dumps({"error": message, "code": code}) if args.json else f"voice-notes: {message}"
    sys.stderr.write(line + "\n")
    return status


def _exit_status(error: NoteError) -> int:
    return {400: 2, 404: EXIT_NOT_FOUND, 409: EXIT_CONFLICT}.get(error.status, 1)


def _ls(args: Any, store: Store, out: TextIO) -> int:
    found = [_row(n) for n in store.ls(args.state, args.number)]
    human = "\n".join(map(_line, found)) or "no notes"
    return _emit(args, out, {"notes": found}, human)


def _show(args: Any, store: Store, out: TextIO) -> int:
    note = store.get(args.id)
    text = store.transcript(args.id)
    return _emit(args, out, {"note": _row(note), "transcript": text}, _safe(text))


def _export(args: Any, store: Store, out: TextIO) -> int:
    note = store.get(args.id)
    document = markdown.raw(note, store.transcript(args.id), note["hv"])
    if args.output is None:
        if args.json:
            return _emit(args, out, {"note": _row(note), "markdown": document}, "")
        out.write(_safe(document) if out.isatty() else document)
        return 0
    try:
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                os.fchmod(fd, 0o600)
            handle.write(document)
    except OSError as error:
        return _fail(args, "write_failed", f"cannot write the file: {error.strerror}", 1)
    return _emit(args, out, {"file": args.output}, f"written to {_safe(args.output)}")


def _retranscribe(args: Any, store: Store, out: TextIO) -> int:
    if not args.yes:
        return _fail(args, "confirm_required", "retranscribe needs --yes", EXIT_REFUSED)
    row = _row(store.requeue(args.id))
    return _emit(args, out, row, _line(row))


def _skip_failed(args: Any, store: Store, out: TextIO) -> int:
    row = _row(store.skip_failed(args.id))
    return _emit(args, out, row, _line(row))


def _delete(args: Any, store: Store, out: TextIO) -> int:
    if not args.yes:
        return _fail(args, "confirm_required", "delete needs --yes", EXIT_REFUSED)
    store.delete(args.id)
    return _emit(args, out, {"deleted": args.id}, f"deleted {args.id}")


def _hand_over(args: Any, store: Store, out: TextIO) -> int:
    note = store.get(args.id)
    if note["state"] not in DONE_STATES:
        return _fail(args, "not_ready", "the transcript is not ready", EXIT_CONFLICT)
    module, adapter = _handoff(args.booted)
    state = adapter.state()
    if state != "on":
        return _fail(args, "off", f"handoff is {state}", EXIT_REFUSED)
    text = store.transcript(args.id)
    try:
        answer = adapter.ingest(note, text, now=args.now)
    except module.HandoffError as error:
        store.handoff_failed(args.id, error.kind, error.message)
        status = EXIT_REFUSED if error.kind in ("not_configured", "unsupported") else 1
        return _fail(args, error.kind, _safe(error.message), status)
    version = int(answer.get("version") or note["hv"] + 1)
    digest = markdown.sha(markdown.raw(note, text, version))
    with store.locked():
        if store.get(args.id)["rev"] != note["rev"]:
            # recording it as handed over would hide that the newer text was never sent
            changed = "the note changed while it was handed over; hand it over again"
            return _fail(args, "conflict", changed, EXIT_CONFLICT)
        row = _row(store.handed_off(args.id, ref="", sha=digest, version=version))
    return _emit(args, out, row, _line(row))


def _gc(args: Any, store: Store, out: TextIO) -> int:
    settings = _settings(args.booted)
    if args.older_than is None:
        days = settings.get("keep_audio_days", 30)
        if not isinstance(days, int) or isinstance(days, bool) or days < 0:
            days = 30  # an unchecked config value
    else:
        days = args.older_than / retention.DAY
    result = retention.gc(
        store,
        now=store.clock.now(),
        keep_audio_days=days,
        keep_notes_days=0,
        bridge_on=_handoff(args.booted)[1].receives(),
        dry_run=args.dry_run,
    )
    removed = result["audio_removed"]
    verb = "would remove" if args.dry_run else "removed"
    human = "\n".join([f"{verb} the audio of {len(removed)} notes", *removed])
    return _emit(args, out, {"removed": removed}, human)


def _usage(args: Any, store: Store, out: TextIO) -> int:
    used, top = store.usage_bytes(), store.limits.max_bytes_total
    free = shutil.disk_usage(limits.existing(store.root)).free
    human = f"{used / limits.GB:.1f} GB of {top / limits.GB:.1f} GB used"
    return _emit(args, out, {"bytes": used, "max_bytes": top, "free_bytes": free}, human)


VERBS = {
    "ls": (_ls, "the notes, newest first"),
    "show": (_show, "one note's transcript"),
    "export": (_export, "one note as Markdown"),
    "handoff": (_hand_over, "hand a note over to the connected assistant"),
    "retranscribe": (_retranscribe, "transcribe again from the kept audio"),
    "skip-failed": (_skip_failed, "give up on the segments that failed"),
    "delete": (_delete, "delete a note and its audio"),
    "gc": (_gc, "remove the audio of old notes that are done"),
    "usage": (_usage, "the space the audio takes"),
}


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        verbs = parser.add_subparsers(dest="verb", metavar="VERB", required=True)
        sub = {name: verbs.add_parser(name, help=text) for name, (_, text) in VERBS.items()}
        sub["ls"].add_argument("--state")
        sub["ls"].add_argument("-n", dest="number", type=_positive, metavar="N")
        for name in ("show", "export", "handoff", "retranscribe", "skip-failed", "delete"):
            sub[name].add_argument("id")
        sub["export"].add_argument("-o", dest="output", metavar="FILE")
        sub["handoff"].add_argument("--now", action="store_true", help="organise it now")
        sub["retranscribe"].add_argument("--yes", action="store_true")
        sub["delete"].add_argument("--yes", action="store_true")
        sub["gc"].add_argument("--older-than", type=_age, metavar="AGE", help="like 30d or 12h")
        sub["gc"].add_argument("--dry-run", action="store_true")

    @staticmethod
    def run(args: Any, out: TextIO) -> int:
        try:
            return VERBS[args.verb][0](args, _store(args.booted), out)
        except NoteError as error:
            return _fail(args, error.code, error.message, _exit_status(error))


COMMAND = Command
