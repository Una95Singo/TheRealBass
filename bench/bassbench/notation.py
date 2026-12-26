"""Bass lines as notated events, and the ABC subset the answer keys use.

Time is counted in ticks, 12 to a quarter note: a 16th is 3 ticks, a triplet
eighth is 4. Pitch is sounding MIDI (open E = 28, low B = 23). ABC keys are in
written pitch, an octave above sounding, as on a normal bass part.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TPB = 12
BEATS_PER_BAR = 4
TPBAR = TPB * BEATS_PER_BAR
TICKS_PER_16TH = TPB // 4


@dataclass(frozen=True)
class Note:
    start: int
    dur: int
    pitch: int
    ghost: bool = False
    slide: bool = False

    @property
    def end(self) -> int:
        return self.start + self.dur


@dataclass
class Line:
    name: str
    bpm: float
    bars: int
    notes: list[Note]
    swing: bool = False
    title: str = ""


@dataclass
class Transcription:
    """What an engine returns: notes on the grid and a confidence per bar (0 to 1)."""

    notes: list[Note]
    bar_confidence: list[float]
    info: dict = field(default_factory=dict)


_STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_FIFTHS = {"Cb": -7, "Gb": -6, "Db": -5, "Ab": -4, "Eb": -3, "Bb": -2, "F": -1, "C": 0}
_FIFTHS |= {"G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7}
_MINOR = {"Ab": -7, "Eb": -6, "Bb": -5, "F": -4, "C": -3, "G": -2, "D": -1, "A": 0}
_MINOR |= {"E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6, "A#": 7}

_TOKEN = re.compile(
    r"""(?P<space>\s+)
      | "(?P<text>[^"]*)"
      | !(?P<deco>[^!]*)!
      | (?P<bar>\|\]|\|\||\|)
      | (?P<acc>\^|_|=)?(?P<name>[A-Ga-gz])(?P<oct>[,']*)(?P<num>\d*)(?P<tie>-)?
    """,
    re.X,
)


def key_signature(key: str) -> dict[str, int]:
    m = re.match(r"([A-G][b#]?)(m|min|maj)?(?:\s|$)", key.strip())
    if not m:
        raise ValueError(f"unsupported key {key!r}")
    table = _MINOR if m.group(2) in ("m", "min") else _FIFTHS
    n = table[m.group(1)]
    if n >= 0:
        return {s: 1 for s in "FCGDAEB"[:n]}
    return {s: -1 for s in "BEADGCF"[:-n]}


def parse_abc(text: str, name: str = "") -> Line:
    """Parse one answer key. Anything outside the agreed subset raises ValueError."""
    head: dict[str, str] = {}
    body: list[str] = []
    for raw in text.splitlines():
        line = raw.split("%", 1)[0].rstrip()
        if not line:
            continue
        m = re.match(r"([A-Za-z]):(.*)", line)
        if m and "K" not in head:
            head[m.group(1)] = m.group(2).strip()
        else:
            body.append(line)
    if head.get("M") not in ("4/4", "C"):
        raise ValueError(f"{name}: only 4/4 is supported, got {head.get('M')!r}")
    if head.get("L") != "1/16":
        raise ValueError(f"{name}: L must be 1/16, got {head.get('L')!r}")
    tempo = re.search(r"1/4\s*=\s*([\d.]+)", head.get("Q", ""))
    if not tempo:
        raise ValueError(f"{name}: Q must give a quarter-note tempo")
    swing = "swing" in head["Q"].lower() or "shuffle" in head["Q"].lower()
    signature = key_signature(head["K"])

    notes: list[Note] = []
    pos, bar = 0, 0  # in 16ths
    accidentals: dict[str, int] = {}
    tie_open = slide = ghost = False
    src = " ".join(body)
    i = 0
    while i < len(src):
        m = _TOKEN.match(src, i)
        if not m:
            raise ValueError(f"{name}: cannot read {src[i : i + 12]!r} in bar {bar + 1}")
        i = m.end()
        if m.group("bar"):
            if pos != 16 * (bar + 1):
                raise ValueError(f"{name}: bar {bar + 1} has {pos - 16 * bar} sixteenths, not 16")
            bar += 1
            accidentals = {}
        elif m.group("deco") is not None:
            # "~)" ends a connected slide: not plucked again. "slide" is a plucked
            # note that slides in, so for rhythm it is an ordinary note.
            if m.group("deco") == "~)":
                slide = True
            elif m.group("deco") == "style=x":
                ghost = True
        elif m.group("name"):
            length = int(m.group("num") or 1)
            letter = m.group("name")
            if letter == "z":
                pos += length
                tie_open = False
                continue
            octave = 5 if letter.isupper() else 6
            octave += m.group("oct").count("'") - m.group("oct").count(",")
            slot = f"{letter.upper()}{octave}"
            if m.group("acc"):
                accidentals[slot] = {"^": 1, "_": -1, "=": 0}[m.group("acc")]
            alter = accidentals.get(slot, signature.get(letter.upper(), 0))
            tied = tie_open and notes and notes[-1].end == pos
            # An accidental carries over a barline on a tied note.
            if tied and not m.group("acc") and notes[-1].pitch % 12 != (_STEP[letter.upper()] + alter) % 12:
                alter = notes[-1].pitch + 12 - (12 * octave + _STEP[letter.upper()])
            pitch = 12 * octave + _STEP[letter.upper()] + alter - 12
            if tied and notes[-1].pitch == pitch:
                last = notes.pop()
                notes.append(Note(last.start, last.dur + length, pitch, last.ghost, last.slide))
            else:
                notes.append(Note(pos, length, pitch, ghost, slide))
            tie_open = bool(m.group("tie"))
            slide = ghost = False
            pos += length
    if pos % 16:
        raise ValueError(f"{name}: last bar is incomplete")

    def tick(p: int) -> int:
        if not swing:
            return p * TICKS_PER_16TH
        beat, rest = divmod(p, 4)
        if rest not in (0, 2):
            raise ValueError(f"{name}: swing lines may only use eighths or longer")
        return beat * TPB + (8 if rest == 2 else 0)

    ticks = [Note(tick(n.start), tick(n.end) - tick(n.start), n.pitch, n.ghost, n.slide) for n in notes]
    return Line(name, float(tempo.group(1)), pos // 16, ticks, swing, head.get("T", name))


def load_abc(path: Path) -> Line:
    return parse_abc(path.read_text(encoding="utf-8"), path.stem)
