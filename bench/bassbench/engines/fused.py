"""Click-aware engine: decide every grid slot instead of finding notes and then snapping.

Because the click is known, the question for each slot is only "is there a new
note here?" and "is the string still sounding?". Evidence from Basic Pitch's
raw activations, SwiftF0, spectral flux and loudness is measured around each
slot and weighed by three tiny networks trained on the DEV basses only
(see train.py). Their probabilities also give each bar an honest confidence.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

from ..grid import TRIPLET, Click, doubt_empty_bars, fit_grid
from ..notation import TPBAR, Note, Transcription
from . import simple

SR = 22050
HOP = 128
WEIGHTS = Path(__file__).with_name("fused_weights.json")
LOW, HIGH = 21, 68  # sounding MIDI range considered


@lru_cache(maxsize=1)
def _bp():
    from basic_pitch import FilenameSuffix, build_icassp_2022_model_path
    from basic_pitch.inference import Model

    return Model(build_icassp_2022_model_path(FilenameSuffix.onnx))


@dataclass
class Evidence:
    """Curves sampled every HOP samples, plus per-pitch activations."""

    flux: np.ndarray  # 3 bands x frames
    level: np.ndarray  # dB below the clip's loud level
    note: np.ndarray  # frames x pitches
    onset: np.ndarray  # frames x pitches
    swift: np.ndarray  # midi or nan
    swift_conf: np.ndarray

    @property
    def fps(self) -> float:
        return SR / HOP


def nothing_played(audio: np.ndarray, sr: int) -> bool:
    """Quiet and steady means hiss or hum. Levels are relative later, so it would look like notes."""
    n = int(0.05 * sr)
    if len(audio) < 4 * n:
        return True
    rms = np.sqrt(np.mean(audio[: len(audio) // n * n].reshape(-1, n) ** 2, axis=1))
    loud, quiet = np.percentile(rms, [95, 10])
    return loud < 0.001 or (loud < 0.03 and loud < 3 * quiet)


def listen(audio: np.ndarray, sr: int) -> Evidence:
    from basic_pitch.inference import run_inference
    from basic_pitch.note_creation import model_frames_to_time

    y = librosa.resample(audio.astype(np.float32), orig_sr=sr, target_sr=SR)
    spec = np.abs(librosa.stft(y, n_fft=1024, hop_length=HOP))
    logs = np.log1p(200 * spec / (np.percentile(spec.max(axis=0), 95) + 1e-9))
    diff = np.maximum(0, logs[:, 3:] - logs[:, :-3])
    diff = np.pad(diff, ((0, 0), (2, 1)))
    freqs = librosa.fft_frequencies(sr=SR, n_fft=1024)
    bands = [(0, 250), (250, 1500), (1500, 8000)]
    flux = np.stack([diff[(freqs >= a) & (freqs < b)].mean(axis=0) for a, b in bands])
    flux /= np.percentile(flux, 98, axis=1, keepdims=True) + 1e-9
    n = flux.shape[1]
    rms = librosa.feature.rms(y=y, frame_length=512, hop_length=HOP)[0][:n]
    level = 20 * np.log10(rms + 1e-6)
    level = np.maximum(level - np.percentile(level, 95), -60.0)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "clip.wav"
        sf.write(wav, y, SR)
        out = run_inference(wav, _bp())
    t_bp = model_frames_to_time(out["note"].shape[0])
    idx = np.clip(np.searchsorted(t_bp, np.arange(n) * HOP / SR), 0, len(t_bp) - 1)
    keep = slice(LOW - 21, HIGH - 21)
    swift, conf = simple.track_swift(y)
    at = np.clip(np.arange(n) * HOP // simple.HOP, 0, len(swift) - 1)
    return Evidence(flux, level, out["note"][idx][:, keep], out["onset"][idx][:, keep], swift[at], conf[at])


def find_grid(ev: Evidence, click: Click) -> tuple[float, int]:
    curve = ev.onset.max(axis=1) + 0.3 * np.clip(ev.flux[1] + ev.flux[2], 0, 3) / 2
    peaks = librosa.util.peak_pick(curve, pre_max=6, post_max=6, pre_avg=20, post_avg=20, delta=0.15, wait=8)
    t = peaks / ev.fps
    ok = (t > click.start - 0.1) & (t < click.end)
    return fit_grid(t[ok], curve[peaks[ok]], click)


def slot_features(ev: Evidence, click: Click, lat: float, step: int) -> tuple[np.ndarray, np.ndarray]:
    """Feature rows for "new note?" and "still sounding?", one per slot."""
    slots = click.bars * TPBAR // step
    width = step * click.tick * ev.fps
    zero = (click.start + lat) * ev.fps
    n = len(ev.level)
    curves = [*ev.flux, ev.onset.max(axis=1)]

    def span(a: float, b: float) -> slice:
        lo = int(np.clip(round(a), 0, n - 1))
        return slice(lo, int(np.clip(round(b), lo + 1, n)))

    raw, sound = [], []
    for k in range(-1, slots + 1):
        c = zero + k * width
        win = span(c - 0.45 * width, c + 0.45 * width)
        near = span(c - 0.2 * width, c + 0.2 * width)
        before = span(c - 0.5 * width, c - 0.12 * width)
        after = span(c + 0.12 * width, c + 0.6 * width)
        row = []
        for curve in curves:
            row += [min(curve[win].max(), 3.0), min(curve[near].max(), 3.0)]
        rise = ev.level[after].max() - ev.level[before].min()
        a, b = ev.note[after].mean(axis=0), ev.note[before].mean(axis=0)
        cos = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))
        moved = float(abs(int(a.argmax()) - int(b.argmax())) > 0)
        row += [np.clip(rise, -20, 40) / 20, ev.level[after].max() / 30, cos, moved * float(a.max()), float(a.max())]
        raw.append(row)
        body = span(c + 0.1 * width, c + 0.9 * width)
        recent = span(c - 4 * width, c + 0.9 * width)
        lv = ev.level[body]
        sound.append(
            [
                lv.mean() / 30,
                lv.min() / 30,
                lv.max() / 30,
                (lv.mean() - ev.level[recent].max()) / 30,
                float(ev.note[body].mean(axis=0).max()),
                float(np.nanmean(ev.swift_conf[body])),
                float((lv > -25).mean()),
            ]
        )
    raw_a, sound_a = np.array(raw), np.array(sound)
    # Each slot also sees its neighbours, so it can tell whose peak it is.
    x_on = np.hstack([raw_a[1:-1], raw_a[:-2], raw_a[2:], np.full((slots, 1), width / ev.fps * 5)])
    after_next = np.vstack([sound_a[2:]])
    x_snd = np.hstack([sound_a[1:-1], sound_a[:-2], after_next, raw_a[1:-1][:, :8], raw_a[2:][:, :8]])
    return x_on, x_snd


def ghost_features(ev: Evidence, click: Click, lat: float, step: int, k: int) -> np.ndarray:
    a = int((click.start + lat + k * step * click.tick) * ev.fps)
    b = min(a + int(step * click.tick * ev.fps), len(ev.level) - 1)
    a = min(a, b - 2)
    seg = ev.level[a:b]
    late = ev.level[a + (b - a) // 2 : b]
    note = ev.note[a:b]
    sw = ev.swift[a:b]
    f = ev.flux[:, max(0, a - 6) : a + 8].max(axis=1)
    return np.array(
        [
            seg.max() / 30,
            (seg.max() - late.mean()) / 30,
            note.max(axis=1).mean(),
            note.mean(axis=0).max(),
            float((~np.isnan(sw)).mean()),
            float(np.nanstd(sw)) if (~np.isnan(sw)).sum() > 3 else 2.0,
            *np.minimum(f, 3.0),
            ev.onset[max(0, a - 6) : a + 8].max(),
        ]
    )


def pick_pitch(ev: Evidence, a: float, b: float) -> tuple[int, float]:
    """Best pitch between two times and its lead over the runner-up."""
    lo = int((a + min(0.03, 0.3 * (b - a))) * ev.fps)
    hi = max(lo + 2, int((b - min(0.02, 0.15 * (b - a))) * ev.fps))
    seg = ev.note[lo:hi]
    if not len(seg):
        return 28, 0.0
    s = np.log(seg + 0.03).mean(axis=0)
    s += 0.5 * ev.onset[max(0, lo - 10) : lo + 6].max(axis=0)
    sw = ev.swift[lo:hi]
    sw = sw[~np.isnan(sw)]
    if len(sw) > 2:
        near = np.arange(LOW, HIGH)
        votes = np.array([(np.abs(sw - m) < 0.6).mean() for m in near])
        s += 1.5 * votes
    order = np.argsort(s)
    return LOW + int(order[-1]), float(s[order[-1]] - s[order[-2]])


class Net:
    """A one-hidden-layer network stored as plain numbers."""

    def __init__(self, d: dict) -> None:
        self.mean, self.std = np.array(d["mean"]), np.array(d["std"])
        self.w = [np.array(w) for w in d["w"]]
        self.b = [np.array(b) for b in d["b"]]

    def __call__(self, x: np.ndarray) -> np.ndarray:
        h = (np.atleast_2d(x) - self.mean) / self.std
        for i, (w, b) in enumerate(zip(self.w, self.b)):
            h = h @ w + b
            if i < len(self.w) - 1:
                h = np.maximum(h, 0)
        return 1 / (1 + np.exp(-np.clip(h[:, 0], -30, 30)))


class FusedEngine:
    name = "fused-grid"

    def __init__(self, weights: dict | None = None) -> None:
        d = weights or json.loads(WEIGHTS.read_text())
        self.onset, self.sound, self.ghost = Net(d["onset"]), Net(d["sound"]), Net(d["ghost"])
        self.conf = Net(d["confidence"]) if "confidence" in d else None

    def transcribe(self, audio: np.ndarray, sr: int, click: Click) -> Transcription:
        if nothing_played(audio, sr):
            return Transcription([], [0.0] * click.bars)
        # Past the end of a short take there is silence, not an echo of its last moment.
        short = int((click.end + 0.5) * sr) - len(audio)
        return self.decode(listen(np.pad(audio, (0, max(0, short))), sr), click)

    def decode(self, ev: Evidence, click: Click) -> Transcription:
        lat, step = find_grid(ev, click)
        x_on, x_snd = slot_features(ev, click, lat, step)
        p_on, p_snd = self.onset(x_on), self.sound(x_snd)
        starts = [k for k in range(len(p_on)) if p_on[k] >= 0.5]
        notes, doubt = [], []
        zero = click.start + lat
        for i, k in enumerate(starts):
            nxt = starts[i + 1] if i + 1 < len(starts) else len(p_on)
            end = k + 1
            while end < nxt and p_snd[end] >= 0.5:
                end += 1
            t0, t1 = zero + k * step * click.tick, zero + end * step * click.tick
            pitch, lead = pick_pitch(ev, t0, t1)
            g = float(self.ghost(ghost_features(ev, click, lat, step, k))[0])
            notes.append(Note(k * step, (end - k) * step, pitch, g >= 0.5))
            doubt.append((k * step // TPBAR, min(lead, 2.0), abs(g - 0.5) * 2))
        rows = bar_features(p_on, p_snd, starts, doubt, click.bars, step)
        conf = self.conf(rows).tolist() if self.conf else [0.0] * click.bars
        conf = doubt_empty_bars(conf, notes)
        info = {"latency": lat, "step": step, "rows": rows}
        return Transcription(notes, conf, info)


def bar_features(p_on, p_snd, starts, doubt, bars: int, step: int) -> np.ndarray:
    per = TPBAR // step
    held = np.array([k not in set(starts) for k in range(len(p_on))])
    rows = []
    for b in range(bars):
        s = slice(b * per, (b + 1) * per)
        sure = np.maximum(p_on[s], 1 - p_on[s])
        off = np.maximum(p_snd[s], 1 - p_snd[s])[held[s]]
        mine = [d for d in doubt if d[0] == b]
        rows.append(
            [
                np.log(sure).sum(),
                np.log(sure.min()),
                np.log(off).sum() if len(off) else 0.0,
                np.log(off.min()) if len(off) else 0.0,
                min([d[1] for d in mine], default=2.0),
                min([d[2] for d in mine], default=1.0),
                len(mine) / 8,
                1.0 if step == TRIPLET else 0.0,
            ]
        )
    return np.array(rows)
