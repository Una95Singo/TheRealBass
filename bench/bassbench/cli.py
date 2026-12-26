"""One command, one dated scoreboard.

    uv run bassbench                 # play-it-in, frozen test set, every engine
    uv run bassbench --set mine      # Una's own recordings, from bench/private/
    uv run --group import bassbench --set import    # bass inside a band
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(var, "1")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
warnings.filterwarnings("ignore")

BENCH = Path(__file__).resolve().parent.parent
RESULTS = BENCH / "results"
PRIVATE = BENCH / "private"
KEYS = BENCH.parent / "gate1" / "keys"

ENGINES = ["simple-pyin", "simple-swiftf0", "basic-pitch", "fused-grid"]
IMPORT_ENGINES = ["basic-pitch", "fused-grid", "spleeter+simple-swiftf0", "spleeter+basic-pitch", "spleeter+fused-grid"]
ORDER = list(dict.fromkeys(ENGINES + IMPORT_ENGINES))
COLUMNS = [
    ("onset_f1", "Onset"),
    ("pitch", "Pitch"),
    ("octave", "Octave"),
    ("duration", "Duration"),
    ("bars_right", "Bars right"),
    ("bars_shown", "Bars shown"),
    ("shown_wrong_rhythm", "Shown, wrong rhythm"),
    ("shown_wrong", "Shown, any error"),
]


class Isolated:
    """Any engine, listening to the bass stem Spleeter pulls out of a mix."""

    def __init__(self, inner) -> None:
        self.inner = inner

    def transcribe(self, audio, sr, click):
        from .engines.spleeter import isolate_bass

        return self.inner.transcribe(isolate_bass(audio, sr), sr, click)


def make_engine(name: str):
    from .engines import simple

    if name.startswith("spleeter+"):
        return Isolated(make_engine(name.removeprefix("spleeter+")))

    if name == "simple-pyin":
        return simple.SimpleEngine(name, simple.track_pyin)
    if name == "simple-swiftf0":
        return simple.SimpleEngine(name, simple.track_swift)
    if name == "basic-pitch":
        from .engines.basic_pitch_engine import BasicPitchEngine

        return BasicPitchEngine()
    if name == "fused-grid":
        from .engines.fused import FusedEngine

        return FusedEngine()
    raise SystemExit(f"unknown engine {name!r}; choose from {', '.join(ORDER)}")


def frozen_jobs(kind: str) -> list[tuple]:
    from . import samples, testset

    # Download before the workers start, so they do not race for the same files.
    repos = {samples.BASSES[b].repo for b in testset.BASSES}
    if kind == "import":
        from .engines import spleeter

        repos |= {"drums", "guitar"}
        spleeter.fetch()
    for repo in sorted(repos):
        samples.fetch(repo)
    return [(kind, s) for s in testset.specs(kind)]


def my_jobs() -> list[tuple]:
    jobs, played = [], set()
    files = sorted(PRIVATE.iterdir()) if PRIVATE.exists() else []
    for wav in files:
        key = KEYS / (re.sub(r"-mic$", "", wav.stem) + ".abc")
        if wav.suffix.lower() == ".wav" and key.exists():
            jobs.append(("mine", (wav, key)))
            played.add(key.stem)
        elif not wav.name.startswith("."):
            print(f"SKIPPED {wav.name}: needs to be a WAV named after a key in {KEYS}", file=sys.stderr)
    for key in sorted(KEYS.glob("*.abc")):
        if key.stem not in played:
            print(f"MISSING {key.stem}.wav", file=sys.stderr)
    if not jobs:
        raise SystemExit(f"no recordings with answer keys in {PRIVATE}")
    return jobs


ENVELOPE_LAG = 0.035  # the onset curve peaks this long after the pluck
USUAL_LATENCY = 0.02  # leave the engines the small delay they expect


def alignment(audio, sr: int, line) -> float:
    """Seconds by which a whole take is late against its key; 0 when the engines can cope alone.

    In the app one clock drives click and recorder. A phone in front of an amp
    has no such clock, so one constant shift per take is measured here. It moves
    the audio only; no note timing reaches the engines.
    """
    import librosa
    import numpy as np

    from .engines import simple
    from .engines.fused import nothing_played
    from .grid import Click

    if nothing_played(audio, sr):
        return 0.0
    y = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sr, target_sr=simple.SR)
    env = librosa.onset.onset_strength(y=y, sr=simple.SR, hop_length=simple.HOP, n_mels=64, fmax=6000)
    env = np.minimum(env / (np.percentile(env, 99) + 1e-9), 1.0)
    click, fps = Click(line.bpm, line.bars), simple.SR / simple.HOP
    want = np.array([click.start + n.start * click.tick for n in line.notes if not n.slide])
    shifts = np.arange(-1.0, 3.0, 0.005)
    fit = []
    for shift in shifts:
        at = np.round((want + shift) * fps).astype(int)
        ok = (at >= 1) & (at < len(env) - 1)
        near = np.maximum(np.maximum(env[at[ok] - 1], env[at[ok]]), env[at[ok] + 1])
        fit.append(near.sum() / len(want) - 0.02 * abs(shift))
    late = float(shifts[int(np.argmax(fit))]) - ENVELOPE_LAG
    return 0.0 if -0.01 <= late <= 0.06 else late - USUAL_LATENCY


def _run_one(job: tuple) -> list[dict]:
    """All engines on one clip. Engines get audio and click only, never the key."""
    import contextlib
    import logging

    import numpy as np

    from .grid import Click
    from .score import score
    from .testset import key_digest

    logging.disable(logging.WARNING)
    engines, (kind, what) = job
    if kind != "mine":
        from .testset import LINES, build

        clip = build(kind, *what)
        key = LINES / f"{what[0].line}.abc"
        audio, sr, line = clip.audio, 44100, clip.line
        name, bass, condition = what[0].name, what[0].bass, what[0].condition
    else:
        import soundfile as sf

        from .notation import load_abc

        wav, key = what
        x, sr = sf.read(wav, always_2d=True, dtype="float32")
        audio, line = np.asarray(x.mean(axis=1)), load_abc(key)
        name, bass = wav.stem, "una"
        condition = "mic" if wav.stem.endswith("-mic") else "cable"
    shift = 0.0
    if kind == "mine":
        shift = alignment(audio, sr, line)
        n = int(abs(shift) * sr)
        audio = audio[n:] if shift > 0 else np.pad(audio, (n, 0))
        if len(audio) / sr < Click(line.bpm, line.bars).end - 60 / line.bpm:
            print(f"SHORT {name}: the recording stops before bar {line.bars} ends", file=sys.stderr)
    rows = []
    for engine in engines:
        t = time.time()
        with open(os.devnull, "w") as null, contextlib.redirect_stdout(null):
            got = make_engine(engine).transcribe(audio, sr, Click(line.bpm, line.bars))
        rows.append(
            {
                "engine": engine,
                "clip": name,
                "line": line.name,
                "bass": bass,
                "condition": condition,
                "shift": round(shift, 3),
                "key_sha256": key_digest(key),
                "seconds": round(time.time() - t, 2),
                "score": score(line, got),
            }
        )
    return rows


def warm_up() -> None:
    """Compile librosa's pitch code once. Workers racing to write its cache can corrupt it."""
    import numpy as np

    from .engines import simple

    y = np.sin(2 * np.pi * 55 * np.arange(simple.SR) / simple.SR).astype(np.float32)
    simple.onsets(y)
    simple.track_pyin(y)


def total(rows: list[dict]):
    from .score import Score

    return sum((r["score"] for r in rows), Score())


def table(rows: list[dict], by: str) -> str:
    names = sorted({r[by] for r in rows}, key=lambda n: ORDER.index(n) if by == "engine" else n)
    out = [
        f"| {by.capitalize()} | " + " | ".join(c for _, c in COLUMNS) + " | Taps per 16 bars | Est. min to fix 16 bars |",
        "|---" * (len(COLUMNS) + 3) + "|",
    ]
    for n in names:
        r = total([x for x in rows if x[by] == n]).rates()
        cells = ["n/a" if r[k] != r[k] else f"{100 * r[k]:.0f}%" for k, _ in COLUMNS]
        out.append(f"| {n} | " + " | ".join(cells) + f" | {r['taps_per_16_bars']:.0f} | {r['minutes_per_16_bars']:.1f} |")
    return "\n".join(out)


def commit() -> str:
    try:
        run = lambda *a: subprocess.run(["git", *a], cwd=BENCH, capture_output=True, text=True)  # noqa: E731
        dirty = run("status", "--porcelain", "--", ".", ":!results").stdout.strip()
        return run("rev-parse", "--short", "HEAD").stdout.strip() + ("+edits" if dirty else "")
    except OSError:
        return "unknown"


def write_report(kind: str, rows: list[dict], label: str, expected: str) -> Path:
    today = datetime.date.today().isoformat()
    base = f"{today}-{kind}" + (f"-{label}" if label else "")
    RESULTS.mkdir(exist_ok=True)
    stem, again = base, 2
    while (RESULTS / f"{stem}.md").exists():  # never overwrite an earlier run
        stem, again = f"{base}-{again}", again + 1
    used = [e for e in ORDER if any(r["engine"] == e for r in rows)]
    best = min(used, key=lambda e: total([r for r in rows if r["engine"] == e]).rates()["minutes_per_16_bars"])
    top = [r for r in rows if r["engine"] == best]
    r = total(top).rates()
    late = {x["clip"]: x["shift"] for x in rows if x["shift"]}
    moved = [f"Moved into line with the click: {', '.join(f'{c} by {s:+.2f} s' for c, s in late.items())}.", ""]
    moved = moved if late else []
    text = [
        f"# {today}: {kind} set, {expected}",
        "",
        f"Code at `{commit()}`. Onset, pitch, octave and duration are judged as notation (see `bench/README.md`).",
        "Minutes are an estimate from counted button taps until Una has been timed.",
        "",
        *moved,
        table(rows, "engine"),
        "",
        f"## {best} by condition",
        "",
        table(top, "condition"),
        "",
        f"## {best} by bass",
        "",
        table(top, "bass"),
        "",
        f"## {best} by line",
        "",
        table(top, "line"),
        "",
    ]
    if r["slide_recall"] == r["slide_recall"]:
        text += [f"Unplucked slide targets found: {100 * r['slide_recall']:.0f}%.", ""]
    if r["ghost_recall"] == r["ghost_recall"]:
        text += [f"Ghost notes marked as ghosts: {100 * r['ghost_recall']:.0f}%.", ""]
    path = RESULTS / f"{stem}.md"
    path.write_text("\n".join(text), encoding="utf-8")
    detail = []
    for x in rows:
        d = {k: v for k, v in x.items() if k != "score"}
        s = vars(x["score"]).copy()
        s["bar_confidence"] = [round(c, 3) for c in s["bar_confidence"]]
        s["seconds"] = round(s["seconds"], 1)
        detail.append({**d, "score": s})
    (RESULTS / f"{stem}.json").write_text(json.dumps(detail) + "\n", encoding="utf-8")

    board = RESULTS / "SCOREBOARD.md"
    if not board.exists():
        board.write_text(
            "# Gate 1 scoreboard\n\nOne row per engine per run, newest last. Written by `uv run bassbench`.\n\n"
            "| Date | Set | Clips | Engine | "
            + " | ".join(c for _, c in COLUMNS)
            + " | Taps per 16 bars | Est. min to fix 16 bars | Detail |\n"
            + "|---" * (len(COLUMNS) + 7)
            + "|\n",
            encoding="utf-8",
        )
    with board.open("a", encoding="utf-8") as f:
        for row in table(rows, "engine").splitlines()[2:]:
            f.write(f"| {today} | {kind} | {expected} {row} [{stem}]({stem}.md) |\n")
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", choices=["frozen", "mine", "import"], default="frozen")
    ap.add_argument("--engines", nargs="+", metavar="NAME")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--label", default="", help="added to the report's file name")
    args = ap.parse_args()
    args.engines = args.engines or (IMPORT_ENGINES if args.set == "import" else ENGINES)
    for e in args.engines:
        if e not in ORDER:
            ap.error(f"unknown engine {e!r}; choose from {', '.join(ORDER)}")
    jobs = my_jobs() if args.set == "mine" else frozen_jobs(args.set)
    if args.set == "import":
        args.workers = min(args.workers, 2)  # four U-Nets per worker need the memory
    warm_up()
    rows: list[dict] = []
    with ProcessPoolExecutor(args.workers) as pool:
        for i, got in enumerate(pool.map(_run_one, [(args.engines, j) for j in jobs]), 1):
            rows += got
            print(f"\r{i}/{len(jobs)} clips", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    expected = f"{len(jobs)} clips"
    if args.set == "mine":
        keys = {j[1][1].stem for j in jobs}
        expected = f"{len(jobs)} clips, {len(keys)} of {len(list(KEYS.glob('*.abc')))} lines"
    path = write_report(args.set, rows, args.label, expected)
    print(path.read_text(encoding="utf-8"))
    print(f"Saved {path} and added to {RESULTS / 'SCOREBOARD.md'}")


if __name__ == "__main__":
    main()
