"""The import test: the same played bass lines inside a small band.

Drums and guitar are CC0 recordings too. The beat is given to the engines as if
the user had tapped it perfectly, and there is no singer, no mastering and no
tempo drift. A pass here would prove little; a failure here is real.
"""

from __future__ import annotations

import re
from functools import lru_cache

import numpy as np

from . import samples
from .notation import TPB, TPBAR, Line
from .render import COUNT_IN_BARS, SR, Clip, ClipSpec, bar_seconds, make_clip

BASS_DB = {"loud": 0.0, "quiet": -6.0}  # bass level against drums plus guitar


@lru_cache(maxsize=None)
def _kit() -> dict[str, list]:
    root = samples.fetch("drums")
    out: dict[str, list] = {}
    for part, pattern in (
        ("kick", r"mid_kick_snon_vl[34]_rr\d\.flac"),
        ("snare", r"mid_snare_center_vl(2\d|3\d)\.flac"),
        ("hat", r"oh_hh_closed_vl[34]_rr\d\.flac"),
    ):
        out[part] = [p for p in sorted(root.rglob("*.flac")) if re.fullmatch(pattern, p.name)]
        if not out[part]:
            raise RuntimeError(f"no drum samples for {part}")
    return out


@lru_cache(maxsize=None)
def _guitar() -> dict[int, list]:
    out: dict[int, list] = {}
    for p in sorted((samples.fetch("guitar") / "notes").glob("*_mf_rr*.wav")):
        out.setdefault(samples.note_number(p.stem.split("_")[0]), []).append(p)
    return out


def _add(out: np.ndarray, x: np.ndarray, t: float, gain: float) -> None:
    a = int(t * SR)
    if 0 <= a < len(out):
        x = x[: len(out) - a]
        out[a : a + len(x)] += gain * x


def backing(line: Line, total: int, rng: np.random.Generator) -> np.ndarray:
    from .render import _repitch

    tick = 60.0 / line.bpm / TPB
    lead = COUNT_IN_BARS * bar_seconds(line.bpm)
    drums, guitar = np.zeros(total), np.zeros(total)
    kit = _kit()

    def hit(part: str, t: float, gain: float) -> None:
        path = kit[part][int(rng.integers(len(kit[part])))]
        x = samples._load(path)[: int(1.0 * SR)]
        _add(drums, x / np.abs(x).max(), t + float(rng.normal(0, 0.004)), gain * float(rng.uniform(0.8, 1.0)))

    starts = {n.start for n in line.notes if not n.ghost}
    off = 8 if line.swing else 6
    for bar in range(-COUNT_IN_BARS, line.bars):
        for beat in range(4):
            tk = bar * TPBAR + beat * TPB
            hit("hat", lead + tk * tick, 0.35)
            hit("hat", lead + (tk + off) * tick, 0.25)
            if beat in (1, 3):
                hit("snare", lead + tk * tick, 0.8)
            if beat in (0, 2) or tk + off in starts and rng.random() < 0.4:
                hit("kick", lead + (tk if beat in (0, 2) else tk + off) * tick, 0.9)
        # Guitar: root, fifth, octave and ninth over the bar's first bass note.
        heard = [n for n in line.notes if n.start >= max(bar, 0) * TPBAR and not n.ghost]
        root = 40 + ((heard[0].pitch if heard else line.notes[0].pitch) - 40) % 12
        for tk in (0, TPB + off, 3 * TPB) if bar % 2 else (0, 2 * TPB):
            for i, semi in enumerate((0, 7, 12, 14)):
                table = _guitar()
                near = min(table, key=lambda m: abs(m - root - semi))
                x = _repitch(samples._load(table[near][int(rng.integers(len(table[near])))]), root + semi - near)
                n = int(1.6 * TPB * tick * SR)
                x = x[:n] * np.linspace(1, 0, len(x[:n])) ** 0.3
                _add(guitar, x, lead + (bar * TPBAR + tk) * tick + 0.008 * i, 0.5)
    rms = lambda a: np.sqrt(np.mean(a**2)) + 1e-9  # noqa: E731
    return drums / rms(drums) + 0.8 * guitar / rms(guitar)


def make_mix(spec: ClipSpec, line: Line) -> tuple[Clip, np.ndarray]:
    """The mixed clip and, for checking isolation only, the bass on its own."""
    level = spec.condition
    solo = make_clip(ClipSpec(spec.name, spec.line, spec.bass, "cable", spec.seed), line)
    rng = np.random.default_rng(spec.seed + 500)
    band = backing(line, len(solo.audio), rng)
    bass = solo.audio.astype(np.float64)
    gain = np.sqrt(np.mean(band**2) / np.mean(bass**2)) * 10 ** (BASS_DB[level] / 20)
    mix = band + gain * bass
    peak = np.abs(mix).max() / 0.9
    solo.spec = spec
    solo.audio = (mix / peak).astype(np.float32)
    return solo, (gain * bass / peak).astype(np.float32)
