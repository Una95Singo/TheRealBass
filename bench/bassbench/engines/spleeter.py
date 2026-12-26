"""Bass isolation with Spleeter's 4-stem model.

Licence: Deezer's paper (JOSS 5(50), 2154, 2020) says both the source code and
the pre-trained models are distributed under the MIT licence. The checkpoint is
downloaded from Deezer's own GitHub release and checked against a fixed hash.
TensorFlow is only needed here, so it lives in the optional "import" group.
"""

from __future__ import annotations

import hashlib
import tarfile
import urllib.request
from functools import lru_cache
from pathlib import Path

import librosa
import numpy as np

from ..samples import cache_dir

URL = "https://github.com/deezer/spleeter/releases/download/v1.4.0/4stems.tar.gz"
SHA256 = "3adb4a50ad4eb18c7c4d65fcf4cf2367a07d48408a5eb7d03cd20067429dfaa8"
SR, FFT, HOP, T, F = 44100, 4096, 1024, 512, 1024
STEMS = ["vocals", "drums", "bass", "other"]


def fetch() -> Path:
    dest = cache_dir() / "spleeter-4stems"
    if (dest / "model.index").exists():
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "4stems.tar.gz"
    urllib.request.urlretrieve(URL, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        archive.unlink()
        raise RuntimeError("Spleeter download does not match the expected hash")
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    archive.unlink()
    return dest


@lru_cache(maxsize=1)
def _networks():
    """Rebuild the four U-Nets (spleeter/model/functions/unet.py) and load Deezer's weights."""
    import tensorflow as tf

    ckpt = tf.train.load_checkpoint(str(fetch() / "model"))
    count = {"conv2d": 0, "conv2d_transpose": 0, "batch_normalization": 0}

    def weights(kind: str, *parts: str) -> list[np.ndarray]:
        n = count[kind]
        count[kind] += 1
        scope = kind if n == 0 else f"{kind}_{n}"
        return [ckpt.get_tensor(f"{scope}/{p}") for p in parts]

    def build(_: str):
        down = [weights("conv2d", "kernel", "bias") for _ in range(6)]
        up = [weights("conv2d_transpose", "kernel", "bias") for _ in range(6)]
        last = weights("conv2d", "kernel", "bias")
        norm = [
            weights("batch_normalization", "gamma", "beta", "moving_mean", "moving_variance")
            for _ in range(12)
        ]

        def bn(x, p):
            gamma, beta, mean, var = p
            return (x - mean) / tf.sqrt(var + 1e-3) * gamma + beta

        def run(x):
            skips, h = [], x
            for i, (k, b) in enumerate(down):
                c = tf.nn.conv2d(h, k, 2, "SAME") + b
                skips.append(c)
                h = tf.nn.elu(bn(c, norm[i]))
            h = skips[5]
            for i, (k, b) in enumerate(up):
                size = [tf.shape(h)[0], h.shape[1] * 2, h.shape[2] * 2, k.shape[2]]
                h = bn(tf.nn.elu(tf.nn.conv2d_transpose(h, k, size, 2, "SAME") + b), norm[6 + i])
                if i < 5:
                    h = tf.concat([skips[4 - i], h], axis=-1)
            k, b = last
            return tf.sigmoid(tf.nn.conv2d(h, k, 1, "SAME", dilations=2) + b) * x

        return tf.function(run)

    return {s: build(s) for s in STEMS}


def isolate_bass(audio: np.ndarray, sr: int) -> np.ndarray:
    """Mono in, mono bass stem out, same rate and length."""
    x = audio if sr == SR else librosa.resample(audio, orig_sr=sr, target_sr=SR)
    window = np.hanning(FFT + 1)[:-1]
    spec = librosa.stft(np.pad(x, (0, FFT)), n_fft=FFT, hop_length=HOP, window=window, center=True)
    n = spec.shape[1]
    padded = np.pad(np.abs(spec[:F]).T, ((0, -n % T), (0, 0)))
    batch = np.repeat(padded.reshape(-1, T, F, 1), 2, axis=-1).astype(np.float32)
    power = {}
    for stem, net in _networks().items():
        # One 12-second segment at a time keeps memory under 2 GB.
        out = np.concatenate([np.asarray(net(batch[i : i + 1])) for i in range(len(batch))])
        power[stem] = out.mean(axis=-1).reshape(-1, F)[:n].T ** 2
    mask = np.zeros(spec.shape)
    mask[:F] = (power["bass"] + 1e-10 / 4) / (sum(power.values()) + 1e-10)
    y = librosa.istft(spec * mask, hop_length=HOP, window=window, center=True, length=len(x))
    y = y.astype(np.float32)
    return y if sr == SR else librosa.resample(y, orig_sr=SR, target_sr=sr)[: len(audio)]
