"""The simple approach: a one-note pitch tracker, an onset detector, and the click."""

from __future__ import annotations

import librosa
import numpy as np

from ..grid import Click, snap_events
from ..notation import Transcription

SR = 22050
HOP = 256
FMIN, FMAX = 29.0, 420.0


def onsets(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP, n_mels=64, fmax=6000)
    env = env / (np.percentile(env, 99) + 1e-9)
    frames = librosa.onset.onset_detect(
        onset_envelope=env, sr=SR, hop_length=HOP, units="frames", normalize=False, delta=0.12, wait=4
    )
    return librosa.frames_to_time(frames, sr=SR, hop_length=HOP), env[frames]


def track_pyin(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    f0, voiced, prob = librosa.pyin(
        y, sr=SR, fmin=FMIN, fmax=FMAX, frame_length=4096, hop_length=HOP, resolution=0.2
    )
    midi = np.where(voiced, librosa.hz_to_midi(np.where(np.isnan(f0), 440.0, f0)), np.nan)
    return midi, prob


_swift = None


def track_swift(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """SwiftF0 stops at 47 Hz, above the low E. Playing the audio at double speed moves
    a bass up an octave into its range; the answer is moved back down."""
    global _swift
    if _swift is None:
        from swift_f0 import SwiftF0

        _swift = SwiftF0(threads=1)
    r = _swift.detect(y, 2 * SR, fmin=2 * FMIN, fmax=2 * FMAX)
    f = np.asarray(r.pitch_hz, dtype=float)
    c = np.asarray(r.confidence, dtype=float)
    t = 2 * np.asarray(r.timestamps, dtype=float)
    midi = np.where((f > 0) & (c > 0.5), librosa.hz_to_midi(np.maximum(f, 1.0)) - 12, np.nan)
    want = np.arange(1 + len(y) // HOP) * HOP / SR
    idx = np.clip(np.searchsorted(t, want), 0, len(t) - 1)
    return midi[idx], c[idx]


class SimpleEngine:
    def __init__(self, name: str, tracker) -> None:
        self.name = name
        self._tracker = tracker

    def transcribe(self, audio: np.ndarray, sr: int, click: Click) -> Transcription:
        y = librosa.resample(audio.astype(np.float32), orig_sr=sr, target_sr=SR)
        on, strength = onsets(y)
        midi, prob = self._tracker(y)
        rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=HOP)[0]
        events = []
        for i, t in enumerate(on):
            stop = on[i + 1] if i + 1 < len(on) else len(y) / SR
            a = int(t * SR / HOP)
            b = max(a + 2, min(int(stop * SR / HOP), len(rms)))
            seg = rms[a:b]
            loud = np.nonzero(seg > max(0.12 * seg.max(), 0.01))[0]
            off = a + (loud[-1] + 1 if len(loud) else 1)
            inner = midi[min(a + 2, off - 1) : off]
            good = inner[~np.isnan(inner)]
            ghost = len(good) < 0.35 * max(1, len(inner)) or (off - a) * HOP / SR < 0.06
            pitch = int(round(np.median(good))) if len(good) else 28
            events.append((float(t), off * HOP / SR, pitch, bool(ghost), float(strength[i])))
        notes, conf, info = snap_events(events, click)
        return Transcription(notes, conf, info)
