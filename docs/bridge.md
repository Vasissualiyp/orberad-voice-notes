# Bridge area: notes (version 1.0)

For people who connect their own assistant program through `command-bridge`. The program lists
these verbs in `describe`:

| Verb | describe entry | params | answer |
|---|---|---|---|
| `notes.ingest` | `{"write": true}` | `{"id": "20301215-a1b2c3", "markdown": str (at most 3 MiB), "version": int >= 1, "now": bool}` | `{"ok": true, "note": {"id", "state": "queued" \| "updated" \| "unchanged", "version"}}` |
| `notes.ls` | `{"ttl": 0}` | `{"ids": [id]}` (1 to 200) | `{"ok": true, "notes": [{"id", "state": "queued" \| "organized" \| "failed", "version", "organized": ISO \| null, "error": str \| null}], "as_of": ISO}`; unknown ids absent |

Rules for the program: `ingest` is idempotent by `id` (the same content answers `unchanged`; a new
`version` replaces what was made from the older one); `now: true` starts organising detached and
still answers at once; never return paths of your machine; `error` texts have at most 300
characters; there are no revisions (ignore `if_rev`). `notes.ls` is optional: without it a note
stays "handed over".

The Markdown:

    ---
    source: orberad-voice-notes
    note_id: 20301215-a1b2c3
    kind: lecture
    title: "The quick test lecture"
    topic: ""
    recorded: "2030-12-15T10:02:11+00:00"
    duration_s: 3540
    segments: 59
    segments_skipped: 0
    edited: false
    language: ""
    version: 2
    ---

    <the transcript, one paragraph per part, blank line between>

Strings are JSON strings on one line. The export of the page and of the command line is the same
document.
