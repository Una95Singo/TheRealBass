# Gate 1 benchmark: can it hear?

Scores how well software turns a recorded bass line into written notes.

```
cd bench
uv run bassbench                              # play-it-in: one bass, known click
uv run --group import bassbench --set import  # bass inside a small band
uv run bassbench --set mine                   # Una's recordings in bench/private/
uv run pytest                                 # needs no downloads
```

The first run downloads about 3 GB of samples to `~/.cache/bassbench`. After
that a run takes two to three minutes on four cores. Each run adds rows to
[`results/SCOREBOARD.md`](results/SCOREBOARD.md) and never overwrites an older
report.

## Una's recordings

Put the WAVs in `bench/private/`, which git ignores, named after their key in
`gate1/keys/`. A second take by mic ends in `-mic`. Time zero must be the first
click. Only this set can pass gate 1. Its reports hold scores, not audio.

The command lists keys with no recording, and the report says how many lines
were scored. A take made away from the click's clock, such as a phone at an amp,
is moved by one constant shift before scoring, and the report says by how much. If
nothing is heard or its start can't be found, it is not scored and the report names it. Keep the
count-in on every take, and start and stop a phone close to the playing.

The five full-song excerpts are not wired in yet: their tempo and answer keys
come with the recordings.

## The stand-in test sets

Real notes, assembled performances. Each note is a CC0 recording of a real
electric bass. `render.py` plays 14 lines written for this test with uneven
timing, dynamics and note lengths, string noise, unplucked slides and a latency
the engines are not told.

- `testset/manifest.json`: 70 clips on three basses. Every line by cable on each
  bass, once by simulated mic, once with timing twice as uneven.
- `testset/import-manifest.json`: 15 clips, five lines with drums and guitar. The
  engines get a perfect beat grid, and there is no singer or mastering.

Both are frozen. A changed key or a render that does not match its checksum
stops the run. Engines are built on three other basses and random lines, and
`tests/test_split.py` guards that split.

These are version 2. Version 1 cut upward slides short; its results are in
`results/v1/`.

Known flaws:

- The lowest notes of `fashionbass` start up to about 0.75 of a semitone sharp
  because its strings are tuned down. Nearly nine in ten of its pitch errors are
  exactly one semitone high, so most are probably the sample's fault. It stays
  in, since a slack low B can do the same.
- Each line's mic and loose clips use one bass each, and the import set reuses
  the same lines and basses. Read the breakdowns as hints.

## What is measured

| Column              | Meaning                                                  |
| ------------------- | -------------------------------------------------------- |
| Onset               | F1 of plucked notes on exactly the written grid position |
| Pitch               | of those, right note name                                |
| Octave              | of those, right octave                                   |
| Duration            | right written length                                     |
| Bars right          | bars with every position, length, pitch and ghost right  |
| Bars shown          | bars confident enough to print as notes, not slashes     |
| Shown, wrong rhythm | of those, bars whose rhythm is wrong. Lower is better    |
| Taps, minutes       | edits with the planned buttons, and an estimated time    |

Minutes assume 1.2 seconds a tap, 5 seconds for each bar that is wrong or held
back as slashes (plus a tap to open it), and two listens. A length fix never costs more than four taps.
Slide marks are not charged. Those numbers are guesses until Una is timed. At 2.5 seconds a tap the
best engine goes from 2.7 to 3.5 minutes, so tap speed decides the result.

## Engines

| Name             | What it does                                                                                  | Licence                                                  |
| ---------------- | --------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `simple-pyin`    | pYIN pitch, onset detector, snap to click                                                     | librosa, ISC                                             |
| `simple-swiftf0` | the same with a small neural pitch tracker                                                    | SwiftF0, MIT, weights in the package                     |
| `basic-pitch`    | Spotify's note model, one note at a time, snapped                                             | Apache-2.0, weights in the package                       |
| `fused-grid`     | asks "new note?" and "still sounding?" at every grid position, using evidence from the others | ours, on the two models above                            |
| `spleeter+…`     | isolates the bass first                                                                       | MIT code; the authors' paper says the models are MIT too |

Not used, because of the weights:

- **Demucs.** The code is MIT. Its author wrote that the weights "are not covered
  by the MIT license, and are provided only for scientific purposes"
  ([issue 327](https://github.com/facebookresearch/demucs/issues/327)).
- **MuScriptor.** Non-commercial.

IDMT-SMT-Bass single tracks are real performances with note labels, but
CC BY-NC-ND, so they are not used either.

To add an engine, give it `transcribe(audio, sr, click)` returning a
`Transcription`, and list it in `cli.py`. `uv run python -m bassbench.train`
retrains `fused-grid`.
