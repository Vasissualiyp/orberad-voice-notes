from __future__ import annotations

import json

from conftest import make, nid
from orberad_voice_notes import markdown


def parse(document: str) -> tuple[dict, str]:
    """The front matter and the body of an exported note."""
    lines = document.split("\n")
    assert lines[0] == "---"
    end = lines.index("---", 1)
    head = {}
    for line in lines[1:end]:
        key, value = line.split(": ", 1)
        try:
            head[key] = json.loads(value)
        except ValueError:
            head[key] = value
    return head, "\n".join(lines[end + 2 :])


def test_front_matter_round_trips(store):
    make(store, texts=("one", "two"), ms=1600)
    title = 'say "hi"\nthen --- stop now é'
    note = {**store.get(nid(1)), "title": title, "topic": "a: b"}
    document = markdown.raw(note, "one\n\ntwo", 2)
    head, body = parse(document)
    assert head == {
        "source": "orberad-voice-notes",
        "note_id": nid(1),
        "kind": "dictation",
        "title": title,
        "topic": "a: b",
        "recorded": note["created"],
        "duration_s": 3,
        "segments": 2,
        "segments_skipped": 0,
        "edited": False,
        "language": "",
        "version": 2,
    }
    assert " " not in document
    assert body == "one\n\ntwo\n"
    assert len(markdown.sha(document)) == 64


def test_edited_and_skipped(store):
    note = make(store, texts=("one", None))
    note = store.skip_failed(nid(1))
    note = store.edit(nid(1), "mine", note["rev"])
    head, body = parse(markdown.raw(note, store.transcript(nid(1)), note["hv"]))
    assert (head["edited"], head["segments_skipped"], head["version"], body) == (
        True,
        1,
        0,
        "mine\n",
    )
