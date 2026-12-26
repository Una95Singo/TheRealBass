"""Train the fused engine's small networks on DEV basses and random lines only.

    uv run python -m bassbench.train            # writes engines/fused_weights.json
"""

from __future__ import annotations

import json
import pickle
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .dev import _STYLES, dev_clip
from .engines import fused
from .grid import Click
from .samples import cache_dir
from .score import score


def _evidence(job: tuple[str, int, int]):
    path = cache_dir() / "dev" / f"{job[0]}-{job[1]}-{job[2]}.pkl"
    if path.exists():
        return pickle.loads(path.read_bytes())
    clip = dev_clip(*job)
    ev = fused.listen(clip.audio, 44100)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps((clip.spec, clip.line, ev)))
    return clip.spec, clip.line, ev


def _examples(item):
    spec, line, ev = item
    click = Click(line.bpm, line.bars)
    lat, step = fused.find_grid(ev, click)
    if any(n.start % step for n in line.notes):
        return None  # wrong feel chosen: nothing useful to learn from
    x_on, x_snd = fused.slot_features(ev, click, lat, step)
    y_on, y_snd = np.zeros(len(x_on)), np.zeros(len(x_on))
    gx, gy = [], []
    for n in line.notes:
        y_on[n.start // step] = 1
        y_snd[n.start // step : n.end // step] = 1
        gx.append(fused.ghost_features(ev, click, lat, step, n.start // step))
        gy.append(float(n.ghost))
    return x_on, y_on, x_snd, y_snd, np.array(gx), np.array(gy)


def _fit(x: np.ndarray, y: np.ndarray, hidden: tuple[int, ...]) -> dict:
    from sklearn.neural_network import MLPClassifier

    mean, std = x.mean(axis=0), x.std(axis=0) + 1e-6
    if len(x) < 3000:
        net = MLPClassifier(hidden, solver="lbfgs", alpha=1.0, max_iter=500, random_state=0)
    else:
        net = MLPClassifier(hidden, alpha=1e-2, max_iter=300, early_stopping=True, random_state=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        net.fit((x - mean) / std, y)
    r = lambda a: np.round(a, 5).tolist()  # noqa: E731
    return {"mean": r(mean), "std": r(std), "w": [r(w) for w in net.coefs_], "b": [r(b) for b in net.intercepts_]}


def _fit_detectors(items: list) -> dict:
    ex = [e for e in map(_examples, items) if e]
    cat = lambda i: np.concatenate([e[i] for e in ex])  # noqa: E731
    return {
        "onset": _fit(cat(0), cat(1), (24,)),
        "sound": _fit(cat(2), cat(3), (16,)),
        "ghost": _fit(cat(4), cat(5), (8,)),
    }


def train(items: list, conf_items: list) -> dict:
    """Confidence is learned on basses the detectors never met: a new user's bass is one of those."""
    rows, right = [], []
    for bass in sorted({spec.bass for spec, _, _ in items}):
        engine = fused.FusedEngine(_fit_detectors([i for i in items if i[0].bass != bass]))
        for spec, line, ev in items + conf_items:
            if spec.bass != bass:
                continue
            got = engine.decode(ev, Click(line.bpm, line.bars))
            rows.append(got.info["rows"])
            right += score(line, got).bar_right
    out = _fit_detectors(items)
    out["confidence"] = _fit(np.concatenate(rows), np.array(right, dtype=float), (6,))
    return out


def jobs(per_style: int, base: int) -> list[tuple[str, int, int]]:
    return [(s, j, base) for s in _STYLES for j in range(per_style)]


def load(js: list) -> list:
    with ProcessPoolExecutor(4) as pool:
        return list(pool.map(_evidence, js, chunksize=2))


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 18
    items = load(jobs(n, 20000))
    conf = load(jobs(6, 60000))
    fused.WEIGHTS.write_text(json.dumps(train(items, conf)) + "\n")


if __name__ == "__main__":
    main()
