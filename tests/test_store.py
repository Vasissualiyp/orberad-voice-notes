from __future__ import annotations

import os
import stat

import pytest

from conftest import audio, limits, make, nid
from orberad_voice_notes import ids, rows
from orberad_voice_notes.store import NoteError, Store


def refused(code, call, *args, **kwargs):
    with pytest.raises(NoteError) as raised:
        call(*args, **kwargs)
    assert raised.value.code == code
    return raised.value


def test_new_id():
    made = ids.new_id(1_900_000_000.0, lambda n: "a1b2c3")
    assert ids.valid(made) and made.endswith("-a1b2c3")
    assert not ids.valid(made + "\n")


def test_create_is_idempotent_and_validated(store):
    first = store.create(nid(1))
    assert store.create(nid(1), "lecture") == first
    assert first["state"] == "recording" and first["rev"] == 1
    for bad in ("../x", "20301215-ABCDEF", nid(1) + "\n", ""):
        assert refused("not_found", store.create, bad).status == 404
    refused("bad_request", store.create, nid(2), "song")
    refused("not_found", store.get, nid(9))
    assert not (store.root / nid(9)).exists()


def test_open_and_count_limits(tmp_path, clock):
    store = Store(tmp_path / "n", clock=clock, limits=limits(max_notes=4))
    for i in range(3):
        store.create(nid(i))
    assert refused("too_many_open", store.create, nid(3)).status == 409
    store.add_segment(nid(0), 1, audio(), "audio/webm", 1)
    store.finish(nid(0))
    store.create(nid(3))
    refused("too_many_notes", store.create, nid(4))
    assert (store.count(), store.open_count()) == (4, 3)


def test_ls_is_ordered_by_creation_not_id(store, clock):
    store.create(nid(9))
    clock.advance(5)
    store.create(nid(1))
    assert [n["id"] for n in store.ls()] == [nid(1), nid(9)]
    assert [n["id"] for n in store.ls(limit=1)] == [nid(1)]
    assert store.ls(state="transcribed") == []


def test_files_and_directories_are_private(store):
    note = make(store)
    directory = store.root / note["id"]
    store.edit(note["id"], "changed", note["rev"])
    assert stat.S_IMODE(store.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    names = {p.name for p in directory.iterdir()}
    assert {"note.json", "seg-0001.webm", "seg-0001.txt", "transcript.md", "edited.md"} <= names
    for path in directory.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name
    assert not list(directory.glob(".*.part"))


@pytest.mark.parametrize(
    ("head", "ext"),
    [(b"OggS", "ogg"), (b"\0\0\0\x18ftyp", "m4a"), (b"fLaC", "flac"), (b"ID3", "mp3")],
)
def test_extension_comes_from_the_bytes(store, head, ext):
    store.create(nid(1))
    seg = store.add_segment(nid(1), 1, audio(head), "audio/webm;codecs=opus", 5)["segments"][0]
    assert seg["ext"] == ext
    assert (store.root / nid(1) / f"seg-0001.{ext}").is_file()


def test_segment_checks_and_retry(store):
    store.create(nid(1))
    add = store.add_segment
    refused("not_audio", add, nid(1), 1, audio(), "application/json", 1)
    refused("bad_segment", add, nid(1), 0, audio(), "audio/webm", 1)
    refused("bad_segment", add, nid(1), 401, audio(), "audio/webm", 1)
    refused("bad_request", add, nid(1), 1, audio(), "audio/webm", 600_001)
    refused("not_found", add, nid(2), 1, audio(), "audio/webm", 1)
    refused("not_audio", add, nid(1), 1, b"x" * 2000, "audio/webm", 1)
    refused("too_short", add, nid(1), 1, audio(size=999), "audio/webm", 1)
    refused("too_large", add, nid(1), 1, audio(size=10**6 + 1), "audio/webm", 1)
    first = add(nid(1), 1, audio(), "application/octet-stream", 7)
    again = add(nid(1), 1, audio(size=3000), "audio/webm", 7)
    assert again == first and len(again["segments"]) == 1 and again["segments"][0]["bytes"] == 2000
    store.finish(nid(1))
    refused("finished", add, nid(1), 2, audio(), "audio/webm", 1)


def test_storage_full_keeps_nothing(tmp_path, clock):
    store = Store(tmp_path / "n", clock=clock, limits=limits(max_bytes_total=3000))
    store.create(nid(1))
    store.add_segment(nid(1), 1, audio(), "audio/webm", 1)
    assert refused("storage_full", store.add_segment, nid(1), 2, audio(), "audio/webm", 1)
    store.add_segment(nid(1), 1, audio(), "audio/webm", 1)  # a retry costs nothing
    assert store.usage_bytes() == 2000
    assert not (store.root / nid(1) / "seg-0002.webm").exists()


def test_finish(store):
    store.create(nid(1))
    assert refused("nothing_recorded", store.finish, nid(1)).status == 409
    for n, ms in ((1, 100_000), (2, 80_000)):
        store.add_segment(nid(1), n, audio(), "audio/webm", ms)
    assert store.finish(nid(1))["kind"] == "dictation"  # not past 180 s
    store.create(nid(2))
    store.add_segment(nid(2), 1, audio(), "audio/webm", 180_001)
    done = store.finish(nid(2))
    assert done["kind"] == "lecture" and done["state"] == "transcribing"
    store.meta(nid(2), kind="dictation")
    assert store.finish(nid(2))["kind"] == "dictation"


def test_next_segment_dictations_jump_a_lecture_backlog(tmp_path, clock):
    store = Store(tmp_path / "n", clock=clock, limits=limits(max_open=200))
    for i in range(110):
        make(store, i, texts=("queue",), ms=200_000)
        clock.advance(1)
    assert store.next_segment()[0] == nid(0)  # oldest first, also past 100 notes
    store.create(nid(500))
    store.add_segment(nid(500), 2, audio(), "audio/webm", 1)
    store.add_segment(nid(500), 1, audio(), "audio/webm", 1)
    assert store.next_segment()[0] == nid(0)  # not finished yet
    store.finish(nid(500))
    found, seg = store.next_segment()
    assert (found, seg["n"]) == (nid(500), 1)


def test_results_are_stitched_and_counted(store):
    note = make(store, texts=("one\ntwo", "", "three"))
    assert note["state"] == "transcribed" and note["chars"] == len("one two\n\nthree")
    assert store.transcript(note["id"]) == "one two\n\nthree"
    assert store.get(note["id"])["chars"] == note["chars"]
    assert store.next_segment() is None


def test_tries(store):
    make(store, texts=("queue",))
    store.segment_done(nid(1), 1, error="busy", count_try=False)
    assert store.get(nid(1))["segments"][0]["tries"] == 0
    for _ in range(3):
        note = store.segment_done(nid(1), 1, error="cannot decode")
    assert note["state"] == "failed" and note["error"] == "cannot decode"
    refused("not_found", store.segment_done, nid(1), 2, text="x")
    refused("not_found", store.segment_done, nid(2), 1, text="x")


def test_skip_failed_finishes_a_note(store):
    note = make(store, texts=("kept", None))
    assert note["state"] == "transcribed" and note["done_at"] is None
    note = store.skip_failed(note["id"])
    assert [s["state"] for s in note["segments"]] == ["ok", "skipped"]
    assert note["done_at"] and note["error"] == ""
    lost = store.skip_failed(make(store, 2, texts=(None,))["id"])
    assert lost["state"] == "failed"


def test_edit(store):
    make(store, texts=("queue",))
    rev = store.get(nid(1))["rev"]
    assert refused("not_ready", store.edit, nid(1), "x", rev).status == 409
    note = store.segment_done(nid(1), 1, text="heard")
    conflict = refused("conflict", store.edit, nid(1), "x", note["rev"] - 1)
    assert conflict.extra == {"current": note["rev"]}
    assert refused("too_large", store.edit, nid(1), "x" * 200_001, note["rev"]).status == 413
    edited = store.edit(nid(1), "fixed", note["rev"])
    assert edited["edited"] and edited["chars"] == 5
    assert store.transcript(nid(1)) == "fixed"
    assert rows.row(edited, edited=True)["edited"] is True


def test_meta(store):
    make(store)
    note = store.meta(nid(1), title="  a\n title ", topic="t", hold=True, kind="lecture")
    assert (note["title"], note["topic"], note["hold"]) == ("a title", "t", True)
    refused("bad_request", store.meta, nid(1), title="x" * 201)
    refused("bad_request", store.meta, nid(1), hold="yes")
    refused("bad_request", store.meta, nid(1), state="organized")
    store.handed_off(nid(1), ref="", sha="0" * 64, version=1)
    store.set_remote(nid(1), {"state": "organized", "error": "", "checked": None})
    assert refused("organized", store.meta, nid(1), title="y").status == 409


def test_handoff_states_and_requeue_keeps_the_version(store):
    make(store)
    note = store.handed_off(nid(1), ref="", sha="0" * 64, version=1)
    assert (note["state"], note["hv"]) == ("handed-off", 1)
    note = store.handoff_failed(nid(1), "usage", "no")
    assert note["handoff_error"]["kind"] == "usage"
    note = store.requeue(nid(1))
    assert (note["state"], note["hv"], note["handoff"]) == ("transcribing", 1, None)
    assert store.transcript(nid(1)) == ""
    refused("not_ready", store.handed_off, nid(1), ref="", sha="", version=2)
    ignored = store.set_remote(nid(1), {"state": "organized"})
    assert ignored["remote"] is None


def test_editing_a_handed_over_note_makes_it_ready_again(store):
    make(store)
    note = store.handed_off(nid(1), ref="", sha="0" * 64, version=1)
    note = store.edit(nid(1), "better", note["rev"])
    assert (note["state"], note["hv"]) == ("transcribed", 1)


def test_requeue_refused_without_audio(store):
    make(store)
    store.drop_audio(nid(1))
    assert refused("audio_gone", store.requeue, nid(1)).status == 409
    assert store.usage_bytes() == 0


def test_read_segment_refuses_links_and_large_files(store, tmp_path):
    seg = make(store)["segments"][0]
    assert store.read_segment(nid(1), seg, 2000) == audio()
    refused("too_large", store.read_segment, nid(1), seg, 1999)
    path = store.segment_path(nid(1), seg)
    target = tmp_path / "elsewhere"
    target.write_bytes(audio())
    path.unlink()
    path.symlink_to(target)
    refused("bad_file", store.read_segment, nid(1), seg, 4000)
    path.unlink()
    os.mkfifo(path)
    refused("bad_file", store.read_segment, nid(1), seg, 4000)
    path.unlink()
    refused("not_found", store.read_segment, nid(1), seg, 4000)


def test_delete_removes_only_its_directory(store):
    make(store, 1)
    make(store, 2)
    store.delete(nid(1))
    assert [n["id"] for n in store.ls()] == [nid(2)]
    assert store.root.is_dir() and not (store.root / nid(1)).exists()
    refused("not_found", store.delete, nid(1))


def test_sweep_parts(store, clock):
    store.create(nid(1))
    old, new = (store.root / nid(1) / f".seg-0001.{x}.part" for x in ("aa", "bb"))
    for path, age in ((old, 3601), (new, 10)):
        path.write_bytes(b"x")
        os.utime(path, (clock.now() - age, clock.now() - age))
    assert store.sweep_parts() == 1
    assert not old.exists() and new.exists()


def test_abandoned(store, clock):
    store.create(nid(1))
    store.add_segment(nid(1), 1, audio(), "audio/webm", 1)
    store.create(nid(2))
    clock.advance(86_000)
    store.create(nid(3))
    assert store.abandoned() == ([], [])
    clock.advance(500)
    assert store.abandoned() == ([nid(1)], [nid(2)])
    assert store.get(nid(1))["finished"] and not store.get(nid(3))["finished"]


def test_late_parts_of_a_note_the_sweep_finished_are_kept(store, clock):
    """A phone offline (or paused) for a day still uploads the rest of its recording."""
    store.create(nid(1))
    store.add_segment(nid(1), 1, audio(), "audio/webm", 1000)
    clock.advance(86_401)
    assert store.abandoned() == ([nid(1)], [])
    store.segment_done(nid(1), 1, text="the quick test sentence")
    store.handed_off(nid(1), ref="", sha="0" * 64, version=1)
    note = store.add_segment(nid(1), 2, audio(), "audio/webm", 1000)
    assert [s["n"] for s in note["segments"]] == [1, 2]
    # what was handed over lacks the new part: it is handed over again, with the next version
    assert note["state"] == "transcribing" and note["handoff"] is None and note["hv"] == 1
    store.finish(nid(1))  # the recording device ends it at last
    refused("finished", store.add_segment, nid(1), 3, audio(), "audio/webm", 1000)


def test_a_late_part_goes_under_the_corrected_transcript(store, clock):
    store.create(nid(1))
    store.add_segment(nid(1), 1, audio(), "audio/webm", 1000)
    clock.advance(86_401)
    store.abandoned()
    note = store.segment_done(nid(1), 1, text="teh quick test")
    store.edit(nid(1), "The quick test.\n", note["rev"])
    store.add_segment(nid(1), 2, audio(), "audio/webm", 1000)
    store.add_segment(nid(1), 3, audio(), "audio/webm", 1000)
    store.segment_done(nid(1), 2, text=" the  second part ")
    store.segment_done(nid(1), 2, text="the second part")  # said twice, kept once
    note = store.segment_done(nid(1), 3, text="")  # silence adds nothing
    assert store.transcript(nid(1)) == "The quick test.\n\nthe second part"
    assert note["chars"] == len(store.transcript(nid(1))) and note["state"] == "transcribed"
    # a new transcription undoes the correction and still has every part, once
    store.requeue(nid(1))
    for n, said in ((1, "one"), (2, "two"), (3, "three")):
        store.segment_done(nid(1), n, text=said)
    assert store.transcript(nid(1)) == "one\n\ntwo\n\nthree"


def test_a_failed_write_doubles_no_late_part(store, clock, monkeypatch):
    store.create(nid(1))
    store.add_segment(nid(1), 1, audio(), "audio/webm", 1000)
    clock.advance(86_401)
    store.abandoned()
    note = store.segment_done(nid(1), 1, text="one")
    store.edit(nid(1), "One.", note["rev"])
    store.add_segment(nid(1), 2, audio(), "audio/webm", 1000)
    write = Store._write
    for fails in (1, 2, 1):  # the disk is full before the text is added, then twice after it
        left = [None] * (fails - 1)

        def full(self, *args, left=left, **kwargs):
            if not left:
                raise OSError("full")
            left.pop()
            return write(self, *args, **kwargs)

        monkeypatch.setattr(Store, "_write", full)
        with pytest.raises(OSError):
            store.segment_done(nid(1), 2, text="two")
        monkeypatch.setattr(Store, "_write", write)
    store.segment_done(nid(1), 2, text="two")
    assert store.transcript(nid(1)) == "One.\n\ntwo"


def test_a_note_the_person_finished_takes_no_more_parts(store):
    make(store)
    refused("finished", store.add_segment, nid(1), 2, audio(), "audio/webm", 1000)
    store.drop_audio(nid(1))
    note = store.get(nid(1))
    note_swept = {**note, "swept": True}
    assert not rows.takes_segments(note_swept)  # never into a note whose audio is gone


def test_row_and_segments_view(store):
    note = make(store, texts=("a", None))
    row = rows.row(note, edited=False)
    assert (row["segments"], row["ok"], row["failed"], row["ms"], row["bytes"]) == (
        2, 1, 1, 2000, 4000,
    )  # fmt: skip
    assert row["audio"] is True and row["rev"] == note["rev"]
    assert set(rows.segments_view(note)[0]) == {"n", "ms", "bytes", "state", "tries", "error"}


def test_delete_and_audio_removal_leave_nothing_after_a_crash(store):
    make(store)
    orphan = store.root / nid(1) / "seg-0002.ogg"
    orphan.write_bytes(b"x")  # written, but the record never was
    store.drop_audio(nid(1))
    assert not orphan.exists() and (store.root / nid(1) / "seg-0001.txt").exists()
    leftover = store.root / f".del-{nid(2)}-00000000"
    leftover.mkdir()
    (leftover / "seg-0001.webm").write_bytes(b"x")
    assert store.count() == 1
    assert store.sweep_parts() == 1 and not leftover.exists()


def test_links_are_not_followed(store, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    store.root.mkdir(parents=True)
    (store.root / nid(5)).symlink_to(outside)
    refused("not_found", store.create, nid(5))
    refused("not_found", store.get, nid(5))
    assert list(outside.iterdir()) == []
    make(store, 1)
    secret = tmp_path / "secret"
    secret.write_text("not a transcript")
    transcript = store.root / nid(1) / "transcript.md"
    transcript.unlink()
    transcript.symlink_to(secret)
    assert store.transcript(nid(1)) == ""
