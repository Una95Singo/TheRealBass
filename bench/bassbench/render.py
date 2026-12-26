"""Play a notated line on a sampled bass the way a person would.

The notes are real recordings. The performance around them is modelled: onset
jitter, slow drift against the click, uneven dynamics, notes released early,
string noise, slides that are not plucked again, and a constant latency the
engines are not told. That makes a stand-in for a player, not a player.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass

import numpy as np
from scipy.signal import butter, fftconvolve, resample_poly, sosfilt

from . import samples
from .notation import BEATS_PER_BAR, TPB, Line, Note

SR = samples.SR
COUNT_IN_BARS = 2


@dataclass(frozen=True)
class ClipSpec:
    name: str
    line: str
    bass: str
    condition: str  # "cable", "loose" (cable, timing twice as uneven) or "mic"
    seed: int


@dataclass
class Clip:
    spec: ClipSpec
    line: Line
    audio: np.ndarray  # float32 mono at SR; time zero is the first count-in click
    onsets: list[float]  # true onset of each note in seconds, latency included
    latency: float


def bar_seconds(bpm: float) -> float:
    return BEATS_PER_BAR * 60.0 / bpm


def _repitch(x: np.ndarray, semitones: float) -> np.ndarray:
    if abs(semitones) < 1e-6:
        return x
    ratio = 2.0 ** (semitones / 12.0)
    pos = np.arange(0, len(x) - 1, ratio)
    return np.interp(pos, np.arange(len(x)), x)


def _note_audio(bass: str, n: Note, seconds: float, rng: np.random.Generator) -> np.ndarray:
    kind = "ghosts" if n.ghost else "notes"
    got = samples.pick(bass, kind, n.pitch, rng)
    real_ghost = got is not None
    if got is None:
        got = samples.pick(bass, "notes", n.pitch, rng)
    assert got is not None
    x, root = got
    x = _repitch(x, 0.0 if root < 0 else n.pitch - root)
    if n.ghost and not real_ghost:
        # No recorded ghost for this bass: choke a real note almost at once.
        t = np.arange(len(x)) / SR
        x = x * np.exp(-t / 0.025)
    return x[: int(seconds * SR)].copy()


def _glide(x: np.ndarray, at: int, interval: int, seconds: float) -> np.ndarray:
    """Bend a sounding note fret by fret so it lands `interval` away at sample `at`."""
    frets = abs(interval)
    span = int(seconds * SR)
    t = np.arange(len(x))
    progress = np.clip((t - (at - span)) / span, 0, 1) * frets
    stepped = np.floor(progress) + np.clip((progress % 1.0 - 0.75) / 0.25, 0, 1)
    semis = np.sign(interval) * np.minimum(stepped, frets)
    pos = np.cumsum(2.0 ** (semis / 12.0))
    return np.interp(pos, t, x, right=0.0)


def perform(line: Line, bass: str, condition: str, seed: int) -> tuple[np.ndarray, list[float], float]:
    rng = np.random.default_rng(seed)
    tick = 60.0 / line.bpm / TPB
    lead = COUNT_IN_BARS * bar_seconds(line.bpm)
    latency = float(rng.uniform(0.0, 0.05))
    total = int((lead + line.bars * bar_seconds(line.bpm) + 1.5) * SR)
    out = np.zeros(total)

    sway = 2.0 if condition == "loose" else 1.0
    drift, onsets, gains = 0.0, [], []
    for n in line.notes:
        drift = 0.85 * drift + float(rng.normal(0, 0.004 * sway))
        onsets.append(lead + n.start * tick + drift + float(rng.normal(0, 0.007 * sway)))
        accent = 1.0 if n.start % TPB == 0 else 0.85
        gains.append(accent * float(rng.uniform(0.7, 1.0)) * (0.55 if n.ghost else 1.0))
    for i in range(1, len(onsets)):
        onsets[i] = max(onsets[i], onsets[i - 1] + 0.03)

    i = 0
    while i < len(line.notes):
        # A slide group is one pluck: the target rings on from the note before.
        group = [i]
        while (
            group[-1] + 1 < len(line.notes)
            and line.notes[group[-1] + 1].slide
            and line.notes[group[-1] + 1].start == line.notes[group[-1]].end
        ):
            group.append(group[-1] + 1)
        first, last = line.notes[i], line.notes[group[-1]]
        t0 = onsets[i]
        written_end = onsets[group[-1]] + last.dur * tick
        nxt = group[-1] + 1
        rest_after = nxt >= len(line.notes) or line.notes[nxt].start > last.end
        if rest_after:
            end = written_end - float(rng.uniform(0.0, 0.15)) * last.dur * tick
        else:
            # Between "tenuto" and slightly detached, never past the next pluck.
            gap = min(float(rng.uniform(0.0, 0.22)) * last.dur * tick, 0.09)
            end = onsets[nxt] - (gap if rng.random() < 0.7 else 0.0)
        end = max(end, t0 + 0.04)
        # Sliding up reads the recording faster, so take enough of it to last.
        reach = max([line.notes[j].pitch - first.pitch for j in group] + [0])
        x = _note_audio(bass, first, (end - t0 + 0.05) * 2 ** (reach / 12), rng)
        for j in group[1:]:
            step = line.notes[j].pitch - line.notes[j - 1].pitch
            x = _glide(x, int((onsets[j] - t0) * SR), step, min(0.12, 0.03 + 0.02 * abs(step)))
        body = int((end - t0) * SR)
        fade = int(0.02 * SR)
        x = x[: body + fade]
        if len(x) > body:
            x[body:] *= np.linspace(1, 0, len(x) - body)
        a = int((t0 + latency) * SR)
        x = x[: total - a]
        out[a : a + len(x)] += gains[i] * x
        if rest_after and not last.ghost:
            rel = samples.pick(bass, "releases", last.pitch, rng)
            if rel is not None:
                r = rel[0][: int(0.4 * SR)] * 0.25 * gains[i]
                b = int((end + latency) * SR)
                r = r[: max(0, total - b)]
                out[b : b + len(r)] += r
        i = nxt

    out /= max(1e-9, np.abs(out).max())
    if condition == "mic":
        # A phone near a small amp: little below 80 Hz, some room, more noise.
        out = sosfilt(butter(2, 80, "highpass", fs=SR, output="sos"), out)
        out = sosfilt(butter(2, 5000, "lowpass", fs=SR, output="sos"), out)
        n_ir = int(0.35 * SR)
        ir = rng.normal(0, 1, n_ir) * np.exp(-np.arange(n_ir) / (0.08 * SR))
        ir *= 0.35 / np.sqrt(np.sum(ir**2))
        ir[0] = 1.0
        out = fftconvolve(out, ir)[:total]
        out /= max(1e-9, np.abs(out).max())
        noise_db, hum_db = -42.0, -60.0
    elif condition in ("cable", "loose"):
        noise_db, hum_db = -62.0, -58.0
    else:
        raise ValueError(condition)
    white = rng.normal(0, 1, total)
    noise = sosfilt(butter(1, 1500, "lowpass", fs=SR, output="sos"), white)
    noise *= 10 ** (noise_db / 20) / noise.std()
    t = np.arange(total) / SR
    hum = sum(np.sin(2 * np.pi * 50 * k * t + k) / k for k in (1, 2, 3))
    out = 0.7 * out + noise + 10 ** (hum_db / 20) * hum
    return out.astype(np.float32), [o + latency for o in onsets], latency


def make_clip(spec: ClipSpec, line: Line) -> Clip:
    audio, onsets, latency = perform(line, spec.bass, spec.condition, spec.seed)
    return Clip(spec, line, audio, onsets, latency)


def fingerprint(audio: np.ndarray) -> str:
    """A checksum coarse enough to survive last-bit differences between machines."""
    small = resample_poly(audio.astype(np.float64), 1, 8)
    return f"{zlib.crc32(np.round(small * 256).astype(np.int16).tobytes()):08x}"
