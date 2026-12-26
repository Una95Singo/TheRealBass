"""Shared pieces for engines: the click grid, latency, and snapping."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .notation import TPB, TPBAR, Note

STRAIGHT = 3  # ticks per slot: 16ths
TRIPLET = 4  # ticks per slot: triplet eighths


@dataclass(frozen=True)
class Click:
    """What the app knows when it records: tempo, count-in and how many bars follow."""

    bpm: float
    bars: int
    count_in_bars: int = 2

    @property
    def tick(self) -> float:
        return 60.0 / self.bpm / TPB

    @property
    def start(self) -> float:
        return self.count_in_bars * TPBAR * self.tick

    @property
    def end(self) -> float:
        return self.start + self.bars * TPBAR * self.tick


def fit_grid(times: np.ndarray, weights: np.ndarray, click: Click) -> tuple[float, int]:
    """Constant latency in seconds, and whether the feel is straight or triplet.

    Each onset is compared with the nearest grid line. A coarse grid has fewer
    lines to be near, so errors are measured as a share of that grid's spacing.
    """
    best = (np.inf, 0.0, STRAIGHT)
    for step in (STRAIGHT, TRIPLET):
        width = step * click.tick
        for lat in np.arange(-0.03, 0.0901, 0.002):
            pos = (times - click.start - lat) / width
            err = np.abs(pos - np.round(pos))
            cost = float(np.average(np.minimum(err, 0.35), weights=weights)) if len(times) else 1.0
            cost += 0.15 * abs(lat - 0.02)
            if step == TRIPLET:
                cost = cost * 1.15 + 0.01  # straight unless the evidence is clear
            if cost < best[0]:
                best = (cost, float(lat), step)
    return best[1], best[2]


# An empty bar is never printed as a confident rest: silence is also what a
# stopped take, a dead cable or a missed note sounds like.
EMPTY_BAR_CONFIDENCE = 0.5


def doubt_empty_bars(conf: list[float], notes: list[Note]) -> list[float]:
    played = {b for n in notes for b in range(n.start // TPBAR, (n.end - 1) // TPBAR + 1)}
    return [c if b in played else min(c, EMPTY_BAR_CONFIDENCE) for b, c in enumerate(conf)]


def snap_events(
    events: list[tuple[float, float, int, bool, float]], click: Click
) -> tuple[list[Note], list[float], dict]:
    """Snap (on, off, midi, ghost, strength) events to the grid, one note per slot."""
    events = [e for e in events if e[0] > click.start - 0.12]
    if not events:
        return [], [0.0] * click.bars, {}
    times = np.array([e[0] for e in events])
    weights = np.array([max(e[4], 1e-3) for e in events])
    lat, step = fit_grid(times, weights, click)
    width = step * click.tick
    slots: dict[int, tuple] = {}
    miss: list[float | None] = [None] * click.bars
    for on, off, midi, ghost, strength in events:
        pos = (on - click.start - lat) / width
        k = int(round(pos))
        if not 0 <= k * step < click.bars * TPBAR:
            continue
        bar = k * step // TPBAR
        miss[bar] = max(miss[bar] or 0.0, abs(pos - k))
        if k not in slots or strength > slots[k][3]:
            slots[k] = (off, midi, ghost, strength)
    keys = sorted(slots)
    notes = []
    for i, k in enumerate(keys):
        off, midi, ghost, _ = slots[k]
        nxt = keys[i + 1] if i + 1 < len(keys) else click.bars * TPBAR // step
        end = int(np.ceil((off - click.start - lat) / width - 0.35))
        end = min(max(end, k + 1), nxt)
        notes.append(Note(k * step, close_gap(k, end, nxt, step), midi, ghost))
    # A bar with no onset gives these engines nothing to be sure about.
    conf = [EMPTY_BAR_CONFIDENCE if m is None else max(0.0, 1.0 - 2.0 * m) for m in miss]
    return notes, doubt_empty_bars(conf, notes), {"latency": lat, "step": step}


def close_gap(k: int, end: int, nxt: int, step: int) -> int:
    """Written length in ticks. A short breath before the next note is phrasing, not a rest."""
    gap = nxt - end
    if gap <= max(1, (nxt - k) // 4):
        end = nxt
    return (end - k) * step
