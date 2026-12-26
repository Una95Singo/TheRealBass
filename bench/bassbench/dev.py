"""Random practice material for building engines. Never uses test lines or test basses."""

from __future__ import annotations

import numpy as np

from .notation import TPB, TPBAR, Line, Note
from .render import SR, Clip, ClipSpec, make_clip

# One beat each, as (offset, length) in 16ths; negative length is a rest.
_CELLS = {
    "quarters": [[(0, 4)]],
    "eighths": [[(0, 2), (2, 2)], [(0, 2), (2, 2)], [(0, 4)]],
    "sixteenths": [
        [(0, 1), (1, 1), (2, 1), (3, 1)],
        [(0, 2), (2, 1), (3, 1)],
        [(0, 1), (1, 1), (2, 2)],
        [(0, 3), (3, 1)],
        [(0, 2), (2, 2)],
    ],
    "rests": [[(0, 2)], [(2, 2)], [], [(0, 4)], [(0, 2), (2, 2)], [(0, 1), (3, 1)]],
}
_STYLES = ["quarters", "eighths", "sixteenths", "shuffle", "ties", "rests", "slides", "ghosts", "low-b"]
_SCALE = [0, 2, 3, 5, 7, 9, 10]


def random_line(style: str, rng: np.random.Generator, bars: int = 8) -> Line:
    cells = _CELLS.get(style) or {
        "shuffle": _CELLS["eighths"],
        "ties": _CELLS["sixteenths"] + _CELLS["quarters"] * 3,
        "slides": _CELLS["eighths"] + _CELLS["quarters"] * 2,
        "ghosts": _CELLS["sixteenths"],
        "low-b": _CELLS["eighths"] + _CELLS["quarters"],
    }[style]
    root = int(rng.integers(23, 26) if style == "low-b" else rng.integers(28, 36))
    top = root + (14 if style == "low-b" else 17)
    pool = [root + 12 * o + s for o in (0, 1) for s in _SCALE if root + 12 * o + s <= top]
    notes: list[Note] = []
    at = 0
    pos16 = []
    for beat in range(bars * 4):
        for off, length in cells[int(rng.integers(len(cells)))]:
            pos16.append((beat * 4 + off, length))
    for start, length in pos16:
        move = rng.random()
        if move > 0.35:
            at = int(np.clip(at + rng.choice([-4, -2, -1, 1, 2, 3, 5]), 0, len(pool) - 1))
        pitch = pool[at]
        s, e = start * TPB // 4, (start + length) * TPB // 4
        if style == "shuffle":
            s, e = (b * TPB + (8 if r else 0) for b, r in (divmod(s, TPB), divmod(e, TPB)))
        prev = notes[-1] if notes else None
        joined = prev is not None and prev.end == s
        if style == "ties" and joined and s % TPB == 0 and rng.random() < 0.4:
            notes[-1] = Note(prev.start, prev.dur + e - s, prev.pitch)
            continue
        slide = style == "slides" and joined and 0 < abs(pitch - prev.pitch) <= 7 and rng.random() < 0.35
        ghost = style == "ghosts" and s % TPB != 0 and rng.random() < 0.35
        if ghost and prev is not None:
            pitch = prev.pitch
        notes.append(Note(s, e - s, pitch, ghost, slide))
    bpm = float(rng.integers(76, 104) if style in ("sixteenths", "ghosts") else rng.integers(72, 150))
    assert all(n.end <= bars * TPBAR for n in notes)
    return Line(f"dev-{style}", bpm, bars, notes, style == "shuffle")


BASSES = ["growlybass", "pastabass", "pbf"]


def recolour(audio: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Random tone: other pickups, strings and tone knobs than the three DEV basses have."""
    spec = np.fft.rfft(audio)
    f = np.maximum(np.fft.rfftfreq(len(audio), 1 / SR), 10.0)
    knots = np.log2([30, 80, 200, 500, 1200, 3000, 8000])
    gain_db = np.interp(np.log2(f), knots, rng.normal(0, 5, len(knots)))
    out = np.fft.irfft(spec * 10 ** (gain_db / 20), len(audio))
    return (0.7 * out / np.abs(out).max()).astype(np.float32)


def dev_clip(style: str, j: int, base: int = 1000) -> Clip:
    i = _STYLES.index(style)
    seed = base + 100 * i + j
    line = random_line(style, np.random.default_rng(seed))
    condition = ("cable", "loose", "cable", "mic")[j % 4]
    spec = ClipSpec(f"dev-{style}-{j}", line.name, BASSES[(i + j) % 3], condition, seed)
    clip = make_clip(spec, line)
    if j % 2:
        clip.audio = recolour(clip.audio, np.random.default_rng(seed + 1))
    return clip


def dev_clips(per_style: int = 4, base: int = 1000) -> list[Clip]:
    return [dev_clip(style, j, base) for style in _STYLES for j in range(per_style)]
