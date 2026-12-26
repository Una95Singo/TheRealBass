"""The frozen test sets: 14 written lines on three basses no engine was built on.

"frozen" is play-it-in, one bass on its own. "import" puts five of the lines in
a small band. `freeze()` writes each manifest once. After that, clips are rebuilt from
the pinned samples and checked against the manifest; a mismatch is an error, not
a new baseline.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .mix import make_mix
from .notation import load_abc
from .render import Clip, ClipSpec, fingerprint, make_clip

ROOT = Path(__file__).resolve().parent.parent / "testset"
LINES = ROOT / "lines"
MANIFESTS = {"frozen": ROOT / "manifest.json", "import": ROOT / "import-manifest.json"}
IMPORT_LINES = ["02-eighths", "04-shuffle", "12-syncopation", "13-groove-16-bars", "14-ballad-16-bars"]
BASSES = ["darkblack", "babyblue", "fashionbass"]


def key_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def planned(kind: str) -> list[ClipSpec]:
    specs = []
    if kind == "import":
        for i, line in enumerate(IMPORT_LINES):
            for j, bass in enumerate(BASSES):
                level = "quiet" if (i + j) % 2 else "loud"
                specs.append(ClipSpec(f"{line}.{bass}.{level}", line, bass, level, 9000 + 10 * i + j))
        return specs
    for i, path in enumerate(sorted(LINES.glob("*.abc"))):
        for j, bass in enumerate(BASSES):
            specs.append(ClipSpec(f"{path.stem}.{bass}.cable", path.stem, bass, "cable", 7000 + 10 * i + j))
        bass = BASSES[i % 3]
        specs.append(ClipSpec(f"{path.stem}.{bass}.mic", path.stem, bass, "mic", 7005 + 10 * i))
        bass = BASSES[(i + 1) % 3]
        specs.append(ClipSpec(f"{path.stem}.{bass}.loose", path.stem, bass, "loose", 7006 + 10 * i))
    return specs


def _make(kind: str, spec: ClipSpec) -> Clip:
    line = load_abc(LINES / f"{spec.line}.abc")
    return make_mix(spec, line)[0] if kind == "import" else make_clip(spec, line)


def freeze(kind: str) -> None:
    manifest = MANIFESTS[kind]
    if manifest.exists():
        raise SystemExit(f"{manifest} exists: the test set is frozen")
    clips = []
    for spec in planned(kind):
        clips.append(
            {
                "name": spec.name,
                "line": spec.line,
                "bass": spec.bass,
                "condition": spec.condition,
                "seed": spec.seed,
                "key_sha256": key_digest(LINES / f"{spec.line}.abc"),
                "audio_crc": fingerprint(_make(kind, spec).audio),
            }
        )
    manifest.write_text(json.dumps({"version": 1, "clips": clips}, indent=2) + "\n")


def specs(kind: str) -> list[tuple[ClipSpec, str, str]]:
    data = json.loads(MANIFESTS[kind].read_text())
    return [
        (
            ClipSpec(c["name"], c["line"], c["bass"], c["condition"], c["seed"]),
            c["key_sha256"],
            c["audio_crc"],
        )
        for c in data["clips"]
    ]


def build(kind: str, spec: ClipSpec, key_sha: str, crc: str) -> Clip:
    path = LINES / f"{spec.line}.abc"
    if key_digest(path) != key_sha:
        raise RuntimeError(f"{path.name} changed after the test set was frozen")
    clip = _make(kind, spec)
    if fingerprint(clip.audio) != crc:
        raise RuntimeError(f"{spec.name}: rendered audio differs from the frozen test set")
    return clip
