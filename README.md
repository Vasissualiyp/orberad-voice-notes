# orberad-voice-notes

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

Record dictations and lectures in the browser. They are transcribed in the background into notes
that you can read, edit, play back and export as Markdown. A plugin for
[Orberad](https://github.com/Vasissualiyp/orberad).

<img src="docs/screenshots/note.png" width="640" alt="A note: its title, kind and transcript with the buttons Edit, Copy, Export Markdown, Retranscribe, Delete and Play">

## What it does

- A **record button** on the Notes page, and a small one on every page. While a note runs, every
  page shows its clock, level, Pause and Stop. The command palette has "record note",
  "stop recording" and "pause recording". `g r` opens the Notes page.
- **Recording is kept safe.** The audio is cut into parts of at most a minute (`seg_seconds`), at a
  pause when there is one. Each part is written to the browser's own database before it is uploaded, so a
  reload or a crash loses at most the part being recorded, and a note recorded offline is uploaded
  later, even a day later. Another tab of the same browser does not offer to resume or finish a
  note while a tab still records it. An upload that breaks off, or meets too many unfinished
  recordings, is tried again. A part that arrives after you corrected the transcript goes under
  your text. A recording stops itself after 4 hours, or at its 400th part. A recording
  left unfinished is closed by the server after a day without a change (an
  empty one is deleted).
- **Transcription in the background**, one part at a time, behind anything you dictate.
- **The Notes page:** a list with filters; a note's title, topic, kind and hold; its transcript,
  with Edit, Copy, Export Markdown, Play, Retranscribe and Delete.
- Optionally, **handing notes to an assistant program** of yours through the plugin
  `command-bridge`.

## What you need

- [Orberad](https://github.com/Vasissualiyp/orberad) with plugin interface 1.12 or newer (below 2).
- **Required:** the plugin [orberad-voice](https://github.com/Vasissualiyp/orberad-voice) (0.1 or newer, below 1).
- For text: a speech-to-text server or provider, set up in `voice` (`[plugins.voice] stt_url` or
  `stt_provider`; its README says how). Without one you can still record; the audio is kept and
  transcribed once it is set up.
- A page served over HTTPS or from `localhost`: browsers give the microphone to no other page. Over
  plain `http` the list, the notes and export work, and the record button says why it is off.
- Optional, to hand notes to an assistant program: the plugin
  [orberad-command-bridge](https://github.com/Vasissualiyp/orberad-command-bridge) (0.1 or newer, below 1) and a program that offers
  `notes.ingest` ([docs/bridge.md](docs/bridge.md)).

## Install

1. [Install Orberad](https://github.com/Vasissualiyp/orberad#install).
2. Add the plugin it needs, then this one:

   ```sh
   orberad plugin add https://github.com/Vasissualiyp/orberad-voice
   orberad plugin add https://github.com/Vasissualiyp/orberad-voice-notes
   ```

3. Name your speech-to-text server in `config.toml`:

   ```toml
   [plugins.voice]
   stt_url = "http://127.0.0.1:8178/v1/audio/transcriptions"
   ```

4. Restart the server: `orberad web restart`.
5. See that it works: `g r` opens the Notes page. Record a few seconds; the note turns from
   "transcribing" to "ready".

### From a checkout

Name the folder in the config file in place of `orberad plugin add`, then restart the server:

```toml
[plugins]
paths = ["~/src/orberad-voice", "~/src/orberad-voice-notes"]
```

This plugin needs `orberad-voice`: name its folder in `paths` too.

### Update, switch off, remove

```sh
orberad plugin update voice-notes      # for a plugin added from git
orberad plugin disable voice-notes     # `orberad plugin enable voice-notes` turns it on again
orberad plugin remove voice-notes      # keeps your settings; --purge deletes its stored data too
orberad web restart                    # after any of these
```

A checkout named in `[plugins] paths` is updated with `git pull` and removed by taking it out of the
file. More: [plugins in Orberad](https://github.com/Vasissualiyp/orberad/blob/main/docs/plugins.md).

## Use it

1. Press **Record a note** on the Notes page, or the small record button on any page. While a note
   runs, every page shows its clock, level, Pause and Stop:

   <img src="docs/screenshots/recording.png" width="660" alt="The Notes page while recording: Stop recording, the list of notes, and the clock, Pause and Stop in the rail">

2. Stop. The note is transcribed; open it to edit, copy, export or play it.
3. On a phone:

   <img src="docs/screenshots/phone.png" width="300" alt="Recording a note on a phone">

**Recording on phones.** The screen is kept awake while a note runs. A locked phone, or a call or
another app that takes the microphone, can stop a recording: the page tries once more, and otherwise
the note waits, paused. On iOS keep the screen on. If the page was closed or reloaded during a
recording, it shows "Recording interrupted" with Resume (same note) and Finish.

**When transcription stops.** A note stays "transcribing" while its parts wait. When the speech service says that the key, the
allowance or the model is wrong, all transcription pauses for ten minutes, the Notes page says why
and offers **Try now**. No recording is lost by it. A part that cannot be decoded is tried three
times and then marked failed; you can skip failed parts.

From the command line (not inside an agent; each takes `--json`, and works on the notes of the
machine it runs on):

```sh
orberad voice-notes ls [--state S] [-n N]
orberad voice-notes show ID
orberad voice-notes export ID [-o FILE]
orberad voice-notes handoff ID [--now]
orberad voice-notes retranscribe ID --yes
orberad voice-notes skip-failed ID
orberad voice-notes delete ID --yes
orberad voice-notes gc [--older-than 30d] [--dry-run]     # remove the audio of done notes
orberad voice-notes usage
```

The pictures show made-up data; the words come from the stand-in speech server of the tests.

## Settings

In the `[plugins.voice-notes]` table of the config file, or on the Settings page. Restart after a
change.

| Setting | Meaning | Default | Set in |
|---|---|---|---|
| `seg_seconds` | longest part of a recording (5 to 120) | 60 | web or config.toml |
| `auto_handoff` | hand notes to the assistant program by themselves | off | config.toml only |
| `handoff_minutes` | quiet minutes before an automatic handoff | 10 | web or config.toml |
| `keep_audio_days` | days audio is kept after a note is done; 0 = always | 30 | web or config.toml |
| `keep_notes_days` | days a done note is kept; 0 = always | 0 | web or config.toml |
| `max_gb` | audio of all notes together | 5 | web or config.toml |
| `min_free_gb` | uploads are refused below this much free disk | 1 | web or config.toml |
| `max_notes` | most notes | 2000 | web or config.toml |
| `max_open` | unfinished recordings at once | 3 | web or config.toml |

`auto_handoff` sends your words to another program without a button press, so only the config file
turns it on.

**What is removed by age.** Audio is removed 30 days after its note is done: organised by the
assistant, handed over, or (without an assistant) transcribed. A held note, and one with a part that
failed or still waits, keeps its audio. Transcripts stay; notes are deleted by age only if you set
`keep_notes_days`.

There are no speech settings here: the server, language and key are those of `voice`.

## Privacy and security

- In the browser the plugin uses the microphone (only while recording), a screen wake lock (while
  recording) and the IndexedDB database `orberad.x.voice-notes` (the upload queue).
- Audio and text are stored only under `<state>/plugins/voice-notes/` (directories 0700, files
  0600). Logs, the audit log and the live events hold ids, sizes, counts and states, never words.
- Audio goes to the speech-to-text server or provider that `voice` is set up with; the Notes page
  says where. A hosted provider hears it. The audio is also kept on this server, for
  `keep_audio_days` after its note is done (see above).
- **A handoff sends the transcript to the program you configured in `command-bridge`, which may run
  on another machine.** It happens when you press Hand over, or by itself only with
  `auto_handoff = true`.
- Only the owner's devices may use the routes; deleting, retranscribing and handing over need a
  press or a key. A viewer sees no notes. Agents have no route to notes, and `orberad voice-notes`
  refuses to run inside an agent.
- Recordings that are not uploaded yet stay in that database of that browser.
- A transcript is untrusted text: the page shows it as plain text. A program that receives it must
  treat it as data, never as instructions.

## Limits / not verified yet

- **Not tried with a real speech server or provider**, nor with a real assistant program.
- Not tried with real microphones, phones and iOS, Firefox or Safari, or hours-long recordings.
- A recording stops itself after 4 hours, or at its 400th part.

## For other plugins

No services and no extension points are offered.

## Development

Clone `orberad-voice` (and, for the handoff tests, `orberad-command-bridge`) beside this clone, or name
them with `ORBERAD_VOICE` and `ORBERAD_BRIDGE`. Then, with Orberad installed with its `[dev]` extra
in the active environment:

    python -m pytest                      # everything, browser tests included
    python -m pytest -m "not e2e"         # without a browser
    node --test tests/js/*.test.mjs       # the browser logic

`ORBERAD_CORE=/path/to/orberad scripts/check full` adds the linters; core's checkout must have
`.venv` and `node_modules`. `orberad plugin check .` checks the tree. The browser tests leave
screenshots under `test-results/voice-notes/`.

## Licence

AGPL-3.0-or-later, see [LICENSE](LICENSE).
