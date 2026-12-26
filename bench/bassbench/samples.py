"""Public-domain (CC0) recordings of single bass notes, fetched at pinned commits.

Every note is a real electric bass recorded one note at a time. The basses are
split in two: DEV basses may be used while building an engine, TEST basses may
only be heard by the frozen test set.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

SR = 44100
_STEP = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}


def cache_dir() -> Path:
    return Path(os.environ.get("BASSBENCH_CACHE", Path.home() / ".cache" / "bassbench"))


REPOS = {
    "black-and-blue": (
        "https://github.com/sfzinstruments/karoryfer.black-and-blue-basses",
        "6e7d674cdb41be7a54dbccb15472401ad01099b9",
        [
            "/Samples/darkblack/reg/*",
            "/Samples/darkblack/ghost/*",
            "/Samples/darkblack/rel/*",
            "/Samples/darkblack/stac/*",
            "/Samples/babyblue/reg/*",
        ],
    ),
    "fashionbass": (
        "https://github.com/sfzinstruments/karoryfer.fashionbass",
        "0703973b300a6bacb837602be9b588ab64732a72",
        ["/notes/*", "/noises/*", "/release/*"],
    ),
    "growlybass": (
        "https://github.com/sfzinstruments/karoryfer.growlybass",
        "4f483268fc66b5a6d5781d421c0d11b8d08d3fc6",
        ["/sustain/*", "/release/*"],
    ),
    "pastabass": (
        "https://github.com/sfzinstruments/karoryfer.pastabass",
        "90135cd026db5d4fa0fe538240b4203f085f5244",
        ["/samples/spaghetti/*"],
    ),
    "pbf": (
        "https://github.com/chickenpickin/PBF",
        "b81da85db41c3b027af64bc105387a7a1f777d4b",
        ["/PBF/*"],
    ),
    # Backing for the import test: a drum kit and an electric guitar.
    "drums": (
        "https://github.com/sfzinstruments/virtuosity_drums",
        "9f04cf9a734527edfbb0a4eee1f674e45bbf71bc",
        [
            "/Samples/mid/kick/*",
            "/Samples/mid/snare/mid_snare_center_*",
            "/Samples/oh/hh/oh_hh_closed_*",
        ],
    ),
    "guitar": (
        "https://github.com/sfzinstruments/karoryfer.emilyguitar",
        "b4920dc662fd9cad6dcaccdeecffdd91c8725d8c",
        ["/notes/*"],
    ),
}


@dataclass(frozen=True)
class Bass:
    key: str
    repo: str
    split: str  # "dev" or "test"
    notes: str  # regex over repo paths; group "n" is the note name
    octave: int  # semitones to add to the file's note name to get sounding MIDI
    ghosts: str | None = None
    releases: str | None = None
    about: str = ""
    exclude: tuple[str, ...] = field(default_factory=tuple)


_N = r"(?P<n>[a-g][b#]?\d)"
BASSES = {
    b.key: b
    for b in [
        Bass(
            "darkblack", "black-and-blue", "test",
            rf"Samples/darkblack/reg/darkblack_{_N}_(mp|mf|f)_rr\d\.wav", -12,
            rf"Samples/darkblack/ghost/darkblack_{_N}_ghost_[pf]_rr\d\.wav",
            rf"Samples/darkblack/rel/darkblack_{_N}_rel_rr\d\.wav",
            "5-string, sampled down to a real low B, with real ghost notes",
        ),
        Bass(
            "babyblue", "black-and-blue", "test",
            rf"Samples/babyblue/reg/babyblue_{_N}_(f|ff)_rr\d\.wav", -12,
            about="second bass from the same library, hard attack",
        ),
        Bass(
            "fashionbass", "fashionbass", "test",
            rf"notes/{_N}_(p|mf|f)_rr\d\.wav", 0,
            r"noises/noise_muted[acdg]_rr\d\.wav",
            rf"release/{_N}_release_rr\d\.wav",
            "old roundwounds, neck pickup, direct",
            # Named F#0, sounds elsewhere.
            exclude=("gb0",),
        ),
        Bass(
            "growlybass", "growlybass", "dev",
            rf"sustain/{_N}_(p|f|ff)_rr\d\.wav", -12,
            None, rf"release/{_N}_rel_rr\d\.wav",
            "Jazz Bass, both pickups, direct",
        ),
        Bass(
            "pastabass", "pastabass", "dev",
            rf"samples/spaghetti/{_N}_vl\d_rr\d\.wav", -12,
            about="Bass VI, roundwounds",
        ),
        Bass("pbf", "pbf", "dev", rf"PBF/\d+_{_N}\.wav", 0, about="Precision Bass"),
    ]
}


def note_number(name: str) -> int:
    m = re.fullmatch(r"([a-g])([b#]?)(\d)", name.lower())
    if not m:
        raise ValueError(name)
    return 12 * (int(m.group(3)) + 1) + _STEP[m.group(1)] + {"": 0, "b": -1, "#": 1}[m.group(2)]


def fetch(repo: str) -> Path:
    """Download the needed part of one sample library, once."""
    url, commit, patterns = REPOS[repo]
    dest = cache_dir() / "samples" / repo
    done = dest / ".complete"
    if done.exists() and done.read_text().strip() == commit:
        return dest
    dest.mkdir(parents=True, exist_ok=True)

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "gc.auto=0", *args], cwd=dest, check=True)

    if not (dest / ".git").exists():
        git("init", "-q")
        git("remote", "add", "origin", url)
    git("config", "remote.origin.promisor", "true")
    git("config", "remote.origin.partialclonefilter", "blob:none")
    git("sparse-checkout", "set", "--no-cone", *patterns)
    git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit)
    git("checkout", "-q", "FETCH_HEAD")
    done.write_text(commit + "\n")
    return dest


@lru_cache(maxsize=None)
def _index(key: str) -> dict[str, dict[int, list[Path]]]:
    bass = BASSES[key]
    root = fetch(bass.repo)
    out: dict[str, dict[int, list[Path]]] = {"notes": {}, "ghosts": {}, "releases": {}}
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.wav"))
    for kind, pattern in (("notes", bass.notes), ("ghosts", bass.ghosts), ("releases", bass.releases)):
        if not pattern:
            continue
        rx = re.compile(pattern, re.I)
        for f in files:
            m = rx.fullmatch(f)
            if not m:
                continue
            name = m.groupdict().get("n")
            if name and name.lower() in bass.exclude:
                continue
            midi = note_number(name) + bass.octave if name else -1
            out[kind].setdefault(midi, []).append(root / f)
    if not out["notes"]:
        raise RuntimeError(f"no samples found for {key} under {root}")
    return out


@lru_cache(maxsize=512)
def _load(path: Path) -> np.ndarray:
    x, sr = sf.read(path, always_2d=True, dtype="float64")
    x = x.mean(axis=1)[: 8 * sr]
    if sr != SR:
        x = resample_poly(x, SR, sr)
    # Trim silence before the pluck so note times mean "when the string speaks".
    peak = np.abs(x).max()
    if peak > 0:
        start = int(np.argmax(np.abs(x) > 0.1 * peak))
        x = x[max(0, start - int(0.003 * SR)) :]
    return x


def pick(key: str, kind: str, midi: int, rng: np.random.Generator) -> tuple[np.ndarray, int] | None:
    """A recording near `midi` and the pitch it was played at, or None."""
    table = _index(key)[kind]
    if not table:
        return None
    nearest = -1 if -1 in table else min(sorted(table), key=lambda m: abs(m - midi))
    paths = table[nearest]
    return _load(paths[int(rng.integers(len(paths)))]), nearest
