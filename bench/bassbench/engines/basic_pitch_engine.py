"""Spotify Basic Pitch (Apache-2.0 code and weights), reduced to one note at a time."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

from ..grid import Click, snap_events
from ..notation import Transcription

_model = None


class BasicPitchEngine:
    name = "basic-pitch"

    def transcribe(self, audio: np.ndarray, sr: int, click: Click) -> Transcription:
        global _model
        from basic_pitch import FilenameSuffix, build_icassp_2022_model_path
        from basic_pitch.inference import Model, predict

        if _model is None:
            _model = Model(build_icassp_2022_model_path(FilenameSuffix.onnx))
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "clip.wav"
            sf.write(wav, audio, sr)
            # Settings from the April engine (backend/transcribe.py).
            _, _, found = predict(
                wav,
                _model,
                onset_threshold=0.5,
                frame_threshold=0.3,
                minimum_note_length=80.0,
                minimum_frequency=30.0,
                maximum_frequency=500.0,
                melodia_trick=True,
            )
        # Keep the loudest of notes that start together; cut each at the next.
        found = sorted(found, key=lambda n: n[0])
        line: list[list] = []
        for on, off, pitch, amp, _ in found:
            if line and on - line[-1][0] < 0.05:
                if amp > line[-1][3]:
                    line[-1] = [line[-1][0], off, pitch, amp]
                continue
            line.append([on, off, pitch, amp])
        for a, b in zip(line, line[1:]):
            a[1] = min(a[1], b[0])
        events = [(float(o), float(f), int(p), False, float(a)) for o, f, p, a in line]
        notes, conf, info = snap_events(events, click)
        return Transcription(notes, conf, info)
