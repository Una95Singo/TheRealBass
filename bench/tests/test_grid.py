import numpy as np
import pytest

from bassbench.grid import STRAIGHT, TRIPLET, Click, fit_grid, snap_events

CLICK = Click(100, 2)


@pytest.mark.parametrize("latency", [0.0, 0.03, 0.06])
def test_latency_is_recovered(latency):
    ticks = np.array([0, 6, 12, 15, 18, 24, 36, 48, 54, 57, 60, 72])
    t = CLICK.start + ticks * CLICK.tick + latency
    got, step = fit_grid(t, np.ones(len(t)), CLICK)
    assert abs(got - latency) < 0.012
    assert step == STRAIGHT


def test_shuffle_is_heard_as_triplets():
    ticks = np.array([b * 12 + o for b in range(8) for o in (0, 8)])
    _, step = fit_grid(CLICK.start + ticks * CLICK.tick, np.ones(16), CLICK)
    assert step == TRIPLET


def test_snap_keeps_one_note_per_slot_and_true_rests():
    at = lambda tick: CLICK.start + tick * CLICK.tick  # noqa: E731
    events = [
        (at(0), at(11), 28, False, 1.0),
        (at(12) + 0.01, at(14), 40, False, 0.2),
        (at(12), at(17), 31, False, 1.0),
        (at(36), at(47), 33, False, 1.0),
    ]
    notes, conf, _ = snap_events(events, CLICK)
    assert [(n.start, n.dur, n.pitch) for n in notes] == [(0, 12, 28), (12, 6, 31), (36, 12, 33)]
    assert len(conf) == 2
