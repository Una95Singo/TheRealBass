"""Every play-it-in engine must read a plain synthetic line. No downloads needed."""

import numpy as np
import pytest

from bassbench.cli import ENGINES, alignment, make_engine
from bassbench.grid import Click
from bassbench.notation import Line, Note
from bassbench.score import score

SR = 44100


def pluck(line, latency=0.02):
    click = Click(line.bpm, line.bars)
    out = np.zeros(int((click.end + 1) * SR))
    rng = np.random.default_rng(0)
    for n in line.notes:
        t = np.arange(int(n.dur * click.tick * 0.95 * SR)) / SR
        f = 440 * 2 ** ((n.pitch - 69) / 12)
        x = sum(np.sin(2 * np.pi * f * h * t) * np.exp(-t * (1 + h)) / h for h in range(1, 9))
        x += 0.5 * rng.normal(0, 1, len(t)) * np.exp(-t / 0.004)
        x[-200:] *= np.linspace(1, 0, 200)
        a = int((click.start + latency + n.start * click.tick) * SR)
        out[a : a + len(x)] += x
    out += rng.normal(0, 1e-3, len(out))
    return (0.6 * out / np.abs(out).max()).astype(np.float32)


@pytest.mark.parametrize("name", ENGINES)
def test_reads_a_plain_line(name):
    pitches = [28, 31, 33, 35, 38, 35, 33, 31] * 2
    line = Line("synthetic", 96, 2, [Note(6 * i, 6, p) for i, p in enumerate(pitches)])
    got = make_engine(name).transcribe(pluck(line), SR, Click(line.bpm, line.bars))
    r = score(line, got).rates()
    assert r["onset_f1"] > 0.85
    assert r["pitch"] > 0.8
    assert len(got.bar_confidence) == 2


@pytest.mark.parametrize("name", ENGINES)
def test_silence_gives_no_confident_bars(name):
    click = Click(100, 2)
    quiet = np.random.default_rng(1).normal(0, 1e-5, int((click.end + 1) * SR)).astype(np.float32)
    got = make_engine(name).transcribe(quiet, SR, click)
    assert all(c < 0.8 for c in got.bar_confidence)


@pytest.mark.parametrize("name", ENGINES)
def test_a_take_that_stops_early_shows_no_confident_empty_bars(name):
    line = Line("synthetic", 96, 4, [Note(6 * i, 6, 28 + i % 5) for i in range(16)])
    audio = pluck(line)[: int((Click(96, 2).end + 0.5) * SR)]
    got = make_engine(name).transcribe(audio, SR, Click(line.bpm, line.bars))
    assert all(c < 0.8 for c in got.bar_confidence[2:])


@pytest.mark.parametrize("late", [0.0, 0.18, 1.3, 6.0, -0.4, -1.5])
def test_a_late_take_is_moved_into_line(late):
    line = Line("synthetic", 120, 4, [Note(t, 6, 28 + t % 7) for t in range(0, 180, 6) if t % 48 != 30])
    audio = pluck(line, latency=0.02)
    n = int(abs(late) * SR)
    audio = np.pad(audio, (n, 0)) if late >= 0 else audio[n:]
    shift, certain = alignment(audio, SR, line)
    assert certain
    assert abs(shift - late) < 0.03


def test_a_take_that_does_not_fit_its_key_is_not_placed():
    played = Line("synthetic", 120, 4, [Note(t, 6, 30) for t in range(0, 180, 9)])
    key = Line("synthetic", 97, 4, [Note(t, 12, 30) for t in (0, 21, 27, 60, 75, 99, 120, 141)])
    assert not alignment(pluck(played), SR, key)[1]


def test_an_even_line_from_a_shared_clock_is_left_where_it_is():
    line = Line("synthetic", 120, 4, [Note(t, 12, 30) for t in range(0, 180, 12)])
    assert alignment(pluck(line, latency=0.02), SR, line) == (0.0, True)


@pytest.mark.parametrize("offbeat", [6, 7, 8])
def test_a_shuffle_is_placed_however_hard_it_swings(offbeat):
    ticks = [b * 12 + o for b in range(15) for o in (0, 8)]
    key = Line("synthetic", 110, 4, [Note(t, 4, 28 + (t // 4) % 7) for t in ticks], swing=True)
    played = [Note(t - 8 + offbeat if t % 12 == 8 else t, 4, 28 + (t // 4) % 7) for t in ticks]
    audio = np.pad(pluck(Line("synthetic", 110, 4, played), latency=0.02), (SR, 0))
    shift, certain = alignment(audio, SR, key, one_clock=False)
    assert certain
    assert abs(shift - 1.0) < 0.05


def test_a_silent_take_is_not_placed():
    line = Line("synthetic", 120, 4, [Note(t, 12, 30) for t in range(0, 180, 12)])
    assert not alignment(np.zeros(8 * SR, dtype=np.float32), SR, line)[1]
