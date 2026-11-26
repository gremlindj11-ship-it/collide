"""Acoustic fingerprints: is this the same recording, whatever the file format?

A compact version of the Haitsma-Kalker fingerprint: for short windows of the track, compare the
energy in neighbouring frequency bands across neighbouring moments and keep only the sign. The
resulting bit pattern survives MP3/AAC/FLAC re-encoding but is different for a different recording
(a remix, an edit with a different arrangement, another track).

This tells apart three things that file names cannot:
  * identical file          -> same bytes (checked separately with SHA-256)
  * same recording, re-encoded -> fingerprints agree, lengths agree
  * different version       -> fingerprints disagree, or lengths differ

EXPERIMENTAL: validated on generated audio only (see tests and docs/RESULTS.md). Thresholds may need
tuning on real music; a mismatch sends a file to review, it never deletes or overwrites anything.
"""
from __future__ import annotations

import subprocess

import numpy as np

from .quality import DecodeError, ffmpeg

FP_SR = 5512
FP_VERSION = 1
WINDOW_SECONDS = 16.0
POINTS = (0.15, 0.45, 0.75)  # where in the track the three windows start
_N, _HOP = 2048, 128
SAME, DIFFERENT = 0.25, 0.38  # bit error rates: below SAME = same recording, above DIFFERENT = not


def _bits(x: np.ndarray) -> np.ndarray:
    if len(x) < _N + _HOP * 8:
        return np.zeros((0, 32), dtype=bool)
    n = 1 + (len(x) - _N) // _HOP
    idx = np.arange(_N)[None, :] + _HOP * np.arange(n)[:, None]
    mag = np.abs(np.fft.rfft(x[idx] * np.hanning(_N).astype(np.float32), axis=1)) ** 2
    freqs = np.fft.rfftfreq(_N, 1 / FP_SR)
    edges = np.geomspace(300, 2000, 34)
    bands = np.stack([mag[:, (freqs >= a) & (freqs < b)].sum(axis=1) for a, b in zip(edges, edges[1:])], axis=1)
    d = bands[:, :-1] - bands[:, 1:]
    return (d[1:] - d[:-1]) > 0


def fingerprint(path: str, duration: float) -> bytes:
    """Three 16-second windows, packed. Raises DecodeError if FFmpeg fails."""
    if not ffmpeg():
        raise DecodeError("FFmpeg is not installed")
    out = []
    for point in POINTS:
        start = max(0.0, duration * point) if duration > WINDOW_SECONDS * 1.5 else 0.0
        p = subprocess.run(
            [ffmpeg(), "-v", "error", "-nostdin", "-ss", f"{start:.2f}", "-i", path, "-t", str(WINDOW_SECONDS), "-map", "0:a:0", "-ac", "1", "-ar", str(FP_SR), "-f", "s16le", "-"],
            capture_output=True, timeout=120,
        )
        if p.returncode != 0:
            raise DecodeError(p.stderr.decode("utf-8", "replace").strip()[:120] or f"exit code {p.returncode}")
        x = np.frombuffer(p.stdout[: len(p.stdout) // 2 * 2], dtype="<i2").astype(np.float32)
        b = _bits(x)
        out.append(np.packbits(b, axis=1).tobytes() if len(b) else b"")
    return b"|".join(len(o).to_bytes(4, "little") + o for o in out)


def _unpack(fp: bytes) -> list[np.ndarray]:
    parts, i = [], 0
    while i < len(fp):
        n = int.from_bytes(fp[i : i + 4], "little")
        raw = fp[i + 4 : i + 4 + n]
        parts.append(np.unpackbits(np.frombuffer(raw, dtype=np.uint8).reshape(-1, 4), axis=1).astype(bool) if n else np.zeros((0, 32), dtype=bool))
        i += 4 + n + 1
    return parts


def distance(a: bytes, b: bytes, max_shift: int = 40) -> float:
    """Bit error rate between two fingerprints, 0 (identical) to about 0.5 (unrelated).
    Each window is allowed to slide by up to ~1 second, since encoders add small delays."""
    if not a or not b:
        return 1.0
    scores = []
    for x, y in zip(_unpack(a), _unpack(b)):
        if len(x) < 100 or len(y) < 100:
            continue
        best = 1.0
        for shift in range(-max_shift, max_shift + 1, 2):
            xs, ys = (x[shift:], y) if shift >= 0 else (x, y[-shift:])
            n = min(len(xs), len(ys))
            if n < 100:
                continue
            best = min(best, float(np.mean(xs[:n] != ys[:n])))
        scores.append(best)
    return float(np.median(scores)) if scores else 1.0


def relation(fp_a: bytes, dur_a: float, fp_b: bytes, dur_b: float) -> str:
    """'same recording', 'different', or 'unsure'."""
    d = distance(fp_a, fp_b)
    if d <= SAME and abs(dur_a - dur_b) <= 2.5:
        return "same recording"
    if d >= DIFFERENT or abs(dur_a - dur_b) > 15:
        return "different"
    return "unsure"
