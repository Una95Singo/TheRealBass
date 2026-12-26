"""Score a transcription against the written line.

Everything is judged as notation, because that is what the player has to fix:
an onset is right only if it sits on the written grid position. Pitch, octave
and duration are judged only on notes whose onset is right, so one fault is not
counted twice.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

from .notation import TICKS_PER_16TH, TPBAR, Line, Note, Transcription

# How long a correction takes. These are assumptions until Una is timed.
SECONDS_PER_TAP = 1.2
SECONDS_PER_WRONG_BAR = 5.0  # spot it, open it, loop it. Also charged to check a bar held back as slashes
LISTENS = 2  # play the line through once to find faults, once to check
CONFIDENT = 0.8  # bars at or above this are shown as notes, below as slashes


@dataclass
class Score:
    ref: int = 0
    est: int = 0
    hit: int = 0  # plucked onsets on the right grid position
    judged: int = 0  # hits plus slide targets found: notes whose length is judged
    pitched: int = 0  # hits where a pitch is written
    pitch_class: int = 0
    octave: int = 0
    duration: int = 0
    slide_ref: int = 0
    slide_hit: int = 0
    ghost_ref: int = 0
    ghost_hit: int = 0
    bars: int = 0
    bars_right: int = 0
    bars_shown: int = 0
    bars_shown_wrong_rhythm: int = 0
    bars_shown_wrong: int = 0
    taps: int = 0
    seconds: float = 0.0
    bar_right: list[bool] = field(default_factory=list)
    bar_confidence: list[float] = field(default_factory=list)

    def __add__(self, other: Score) -> Score:
        a, b = asdict(self), asdict(other)
        return Score(**{k: a[k] + b[k] for k in a})

    def rates(self) -> dict[str, float]:
        def ratio(a: float, b: float) -> float:
            return a / b if b else float("nan")

        return {
            "onset_precision": ratio(self.hit, self.est),
            "onset_recall": ratio(self.hit, self.ref),
            "onset_f1": ratio(2 * self.hit, self.ref + self.est),
            "pitch": ratio(self.pitch_class, self.pitched),
            "octave": ratio(self.octave, self.pitch_class),
            "duration": ratio(self.duration, self.judged),
            "slide_recall": ratio(self.slide_hit, self.slide_ref),
            "ghost_recall": ratio(self.ghost_hit, self.ghost_ref),
            "bars_right": ratio(self.bars_right, self.bars),
            "bars_shown": ratio(self.bars_shown, self.bars),
            "shown_wrong_rhythm": ratio(self.bars_shown_wrong_rhythm, self.bars_shown),
            "shown_wrong": ratio(self.bars_shown_wrong, self.bars_shown),
            "taps_per_16_bars": ratio(16 * self.taps, self.bars),
            "minutes_per_16_bars": ratio(16 * self.seconds, 60 * self.bars),
        }


def _pitch_taps(have: int, want: int) -> int:
    """Fewest taps with one-semitone and one-octave buttons."""
    d = want - have
    return min(abs(o) + abs(d - 12 * o) for o in range(-4, 5))


def _length_taps(ticks: int) -> int:
    return min(4, math.ceil(abs(ticks) / TICKS_PER_16TH))


def bar_taps(ref: list[Note], est: list[Note]) -> int:
    """Taps to turn the drafted bar into the written one with the planned buttons."""
    taps = 0
    left = {n.start: n for n in est}
    if len(left) != len(est):
        raise ValueError("an engine returned two notes at one position; a bass line has one")
    missing = []
    for r in ref:
        e = left.pop(r.start, None)
        if e is None:
            missing.append(r)
            continue
        fix = _length_taps(r.dur - e.dur)
        if r.ghost != e.ghost:
            fix += 1
        if not r.ghost:
            fix += _pitch_taps(e.pitch, r.pitch)
        taps += fix + (1 if fix else 0)
    for r in missing:
        near = [s for s in left if abs(s - r.start) <= TICKS_PER_16TH + 1]
        if near:
            e = left.pop(min(near, key=lambda s: abs(s - r.start)))
            taps += 2 + _length_taps(r.dur - e.dur) + (0 if r.ghost else _pitch_taps(e.pitch, r.pitch))
        else:
            # Split a neighbour, then pitch the new note from it.
            before = [n for n in ref if n.start < r.start and not n.ghost]
            taps += 2 + (1 if r.ghost else _pitch_taps(before[-1].pitch, r.pitch) if before else 3)
    return taps + 2 * len(left)


def _bar_key(notes: list[Note], bar: int) -> tuple:
    return tuple((n.start - bar * TPBAR, n.dur, -1 if n.ghost else n.pitch, n.ghost) for n in notes)


def _as_swing(notes: list[Note]) -> list[Note]:
    """Under a swing heading, plain eighths and long-short triplets are the same music.

    Light swing sits nearer the straight grid, and an engine that writes it as
    eighths is right.
    """
    move = lambda t: t + 2 if t % 12 == 6 else t  # noqa: E731
    return [Note(move(n.start), move(n.end) - move(n.start), n.pitch, n.ghost, n.slide) for n in notes]


def score(line: Line, got: Transcription) -> Score:
    if line.swing and not any(n.start % 12 in (4, 8) for n in got.notes):
        got = Transcription(_as_swing(got.notes), got.bar_confidence, got.info)
    # A connected slide is not plucked, so finding it is reported on its own.
    slides = {n.start for n in line.notes if n.slide}
    s = Score(ref=len(line.notes) - len(slides), bars=line.bars)
    s.est = sum(n.start not in slides for n in got.notes)
    est_at = {n.start: n for n in got.notes}
    for r in line.notes:
        e = est_at.get(r.start)
        s.slide_ref += r.slide
        s.ghost_ref += r.ghost
        if e is None:
            continue
        s.hit += not r.slide
        s.judged += 1
        s.slide_hit += r.slide
        s.ghost_hit += r.ghost and e.ghost
        s.duration += e.dur == r.dur
        if not r.ghost:
            s.pitched += 1
            if not e.ghost and (e.pitch - r.pitch) % 12 == 0:
                s.pitch_class += 1
                s.octave += e.pitch == r.pitch
    seen: set[tuple] = set()
    for b in range(line.bars):
        ref = [n for n in line.notes if n.start // TPBAR == b]
        est = [n for n in got.notes if n.start // TPBAR == b]
        want = _bar_key(ref, b)
        right = want == _bar_key(est, b)
        rhythm = [(n.start, n.dur) for n in ref] == [(n.start, n.dur) for n in est]
        conf = got.bar_confidence[b] if b < len(got.bar_confidence) else 0.0
        shown = conf >= CONFIDENT
        taps = 0 if right else bar_taps(ref, est)
        if want in seen:
            taps = min(taps, 2)  # "copy bar" from the one already fixed
        seen.add(want)
        taps += not shown  # accept or open the held-back draft
        s.bars_right += right
        s.bars_shown += shown
        s.bars_shown_wrong += shown and not right
        s.bars_shown_wrong_rhythm += shown and not rhythm
        s.taps += taps
        s.seconds += LISTENS * 240.0 / line.bpm + taps * SECONDS_PER_TAP
        s.seconds += 0.0 if right and shown else SECONDS_PER_WRONG_BAR
        s.bar_right.append(bool(right))
        s.bar_confidence.append(float(conf))
    return s
