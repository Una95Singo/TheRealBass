# Gate 1 recording pack

What Una plays, and what the right answer is.

- `keys/*.abc`: one answer key per clip. The same file prints the page Una reads
  and is the key the benchmark scores against. All twelve lines were written for
  this test; none is taken from a song.
- `tools/recording-list.html`: the one-page recording list.
- `tools/render-keys.mjs`: prints the list and the notation to one PDF.

Recordings never go in this repo. It is public.

## Key format

- `M:4/4`, `L:1/16`, bass clef, written pitch: open E is `E,,` and sounds an
  octave lower. Open low B is `B,,,`.
- Bar 1 of the key is bar 3 of the recording, after two bars of click.
- `!style=x!` marks a ghost note. Its pitch only says which string to mute.
- `!slide!` marks a slide into that note. In clip 7, a slide in the middle of a
  bar is not plucked again, so it may have no clear attack. Clip 12's is plucked.
- `Q:1/4=110 "swing 8ths"` means written straight and played swung.
- Text in double quotes above a note is a chord symbol, not an event to score.

A change to a key after Una has recorded it changes the test. Log it in
`DECISIONS.md`.
