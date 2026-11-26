"""Tempo, key and a sound fingerprint from the audio itself.

Design choices, and what is uncertain:
  * Tempo: onset-strength envelope -> autocorrelation -> a comb over many beat periods, which
    gives a precise value. Which OCTAVE is right (87 or 174?) is a known unsolved problem in the
    research and is sometimes ambiguous even to people, so the alternative is always reported.
  * Key: averaged chroma against key profiles (Krumhansl-Kessler by default). The usual errors
    are the relative major/minor and the fifth, which still mix acceptably.
  * Every value carries a 0-1 confidence that comes from how clear the evidence was, not from
    a guess. Benchmarks live in docs/RESULTS.md.
"""
from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass, field

import numpy as np

from ..quality import ffmpeg

SR = 22050
VERSION = 3
RANGE = (88.0, 176.0)  # tempos are reported inside this range; the other octave is given as the alternative

PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
CAM_MAJOR = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1]
CAM_MINOR = [5, 12, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10]
PROFILES = {
    "krumhansl": ([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
                  [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]),
    "temperley": ([5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0],
                  [5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0]),
}


@dataclass
class Analysis:
    bpm: float = 0.0
    bpm_alt: float = 0.0  # the other plausible octave (half or double)
    bpm_conf: float = 0.0
    key: str = ""  # Camelot, e.g. "8A"
    key_name: str = ""
    key_alt: str = ""
    key_conf: float = 0.0
    energy: float = 0.0  # 0-1, from loudness and how busy the track is
    seconds: float = 0.0
    feat: list[float] = field(default_factory=list)  # sound fingerprint for the "sounds alike" map
    version: int = VERSION
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def decode(path: str, start: float = 0.0, seconds: float | None = None) -> np.ndarray:
    cmd = [ffmpeg(), "-v", "error", "-nostdin"]
    if start:
        cmd += ["-ss", f"{start:.2f}"]
    cmd += ["-i", path]
    if seconds:
        cmd += ["-t", f"{seconds:.2f}"]
    cmd += ["-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    import os

    p = subprocess.run(cmd, capture_output=True, timeout=300, creationflags=0x00004000 if os.name == "nt" else 0)  # at most four minutes of mono audio: about 21 MB
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip()[:120] or f"FFmpeg exit code {p.returncode}")
    return np.frombuffer(p.stdout[: len(p.stdout) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def _stft_mag(x: np.ndarray, n_fft: int, hop: int) -> np.ndarray:
    if len(x) < n_fft:
        x = np.pad(x, (0, n_fft - len(x)))
    n = 1 + (len(x) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n)[:, None]
    return np.abs(np.fft.rfft(x[idx] * np.hanning(n_fft).astype(np.float32), axis=1)).astype(np.float32)


# ------------------------------------------------------------------- tempo


def onset_envelope(x: np.ndarray, hop: int = 256) -> tuple[np.ndarray, float]:
    mag = _stft_mag(x, 1024, hop)
    logm = np.log1p(100.0 * mag)
    flux = np.maximum(np.diff(logm, axis=0), 0.0)
    # three bands so a busy hi-hat cannot drown the kick
    edges = [0, 12, 100, flux.shape[1]]
    env = sum(flux[:, a:b].sum(axis=1) / max(b - a, 1) ** 0.5 for a, b in zip(edges, edges[1:]))
    k = 43
    env = env - np.convolve(env, np.ones(k) / k, mode="same")
    return np.maximum(env, 0.0), SR / hop


def _acf(env: np.ndarray) -> np.ndarray:
    n = len(env)
    f = np.fft.rfft(env - env.mean(), 2 * n)
    acf = np.fft.irfft(f * np.conj(f))[:n]
    return acf / (acf[0] + 1e-9)


def estimate_tempo(x: np.ndarray, lo: float = 44.0, hi: float = 200.0) -> tuple[float, float, float]:
    """Returns (bpm, alternative_octave_bpm, confidence 0-1)."""
    env, fr = onset_envelope(x)
    if len(env) < fr * 8 or env.max() <= 0:
        return 0.0, 0.0, 0.0
    acf = _acf(env)
    lags = np.arange(len(acf), dtype=np.float64)
    bpms = np.arange(lo, hi + 0.01, 0.05)
    periods = 60.0 * fr / bpms
    kmax = 16
    comb = np.zeros_like(bpms)
    weight = 0.0
    for k in range(1, kmax + 1):
        pos = periods * k
        ok = pos < len(acf) * 0.5
        w = 1.0 / np.sqrt(k)
        comb += np.where(ok, np.interp(pos, lags, acf), 0.0) * w
        weight += w
    comb /= weight
    best = int(np.argmax(comb))
    bpm = float(bpms[best])
    # --- which octave? The evidence cannot settle this (87 and 174 fit the same audio equally
    # well, and people disagree too), so COLLIDE does what DJ software does: one fixed range,
    # and it always reports the other octave as the alternative.
    chosen = bpm
    while chosen < RANGE[0]:
        chosen *= 2
    while chosen >= RANGE[1]:
        chosen /= 2
    alt = chosen / 2 if chosen >= (RANGE[0] * RANGE[1]) ** 0.5 else chosen * 2
    # refine around the chosen octave
    near = (bpms > chosen * 0.97) & (bpms < chosen * 1.03)
    if near.any():
        chosen = float(bpms[near][np.argmax(comb[near])])
    # confidence: how far the winning peak stands above unrelated tempos
    related = np.zeros_like(bpms, dtype=bool)
    for r in (0.5, 2 / 3, 0.75, 1.0, 4 / 3, 1.5, 2.0):
        related |= np.abs(bpms / (chosen * r) - 1) < 0.04
    rival = float(comb[~related].max()) if (~related).any() else 0.0
    top = float(np.interp(chosen, bpms, comb))
    clarity = max(0.0, min(1.0, (top - rival) / (abs(top) + 1e-9)))
    strength = max(0.0, min(1.0, top * 4))  # a beatless track has a flat comb, however "clear" its tallest bump
    conf = min(1.0, clarity * strength * 3)
    return round(chosen, 2), round(alt, 2), round(conf, 3)


# --------------------------------------------------------------------- key


def chroma(x: np.ndarray, bass_weight: float = 0.3, harmonics: int = 4, percussive_cut: bool = False) -> np.ndarray:
    """Pitch-class strength, built to resist the two things that fool simple key finders:

    * overtones: every note also sounds a fifth above itself (its 3rd harmonic), which drags the
      answer one step round the Camelot wheel. Each candidate note is therefore scored by adding
      up its own harmonics, so true fundamentals win.
    * drums: optionally (percussive_cut) only energy that persists across frames is kept. Off by
      default: it made no difference on the benchmark and costs a lot of memory.

    The bass register is weighted up because the bass line usually sits on the home note.
    """
    n_fft = 8192
    mag = _stft_mag(x, n_fft, 2048)
    freqs = np.fft.rfftfreq(n_fft, 1 / SR)
    if percussive_cut and mag.shape[0] >= 9:
        # keep energy that persists across neighbouring frames (notes), drop what flashes by (drum hits)
        k = 9
        pad = np.pad(mag, ((k // 2, k // 2), (0, 0)), mode="edge")
        mag = np.minimum(mag, np.median(np.stack([pad[i : i + mag.shape[0]] for i in range(k)]), axis=0))
    spec = np.log1p(10 * mag).mean(axis=0)
    spec = np.maximum(spec - np.convolve(spec, np.ones(301) / 301, mode="same"), 0)  # flatten the overall tilt
    # candidate fundamentals on a 36-per-octave grid from 41 Hz (E1) to 1 kHz
    steps = np.arange(int(36 * np.log2(1000 / 41.2)))
    f0 = 41.2 * 2 ** (steps / 36)
    sal = np.zeros(len(f0))
    for h in range(1, harmonics + 1):
        sal += (0.7 ** (h - 1)) * np.interp(f0 * h, freqs, spec, right=0.0)
    pos = np.round(36 * np.log2(f0 / 261.6256)).astype(int) % 36
    low, high = np.zeros(36), np.zeros(36)
    np.add.at(low, pos[f0 < 220], sal[f0 < 220])
    np.add.at(high, pos[f0 >= 220], sal[f0 >= 220])
    both = low + high
    s = (-1, 0, 1)[int(np.argmax([both[(np.arange(12) * 3 + d) % 36].sum() for d in (-1, 0, 1)]))]

    def twelve(fine):
        c = np.array([fine[(k * 3 + s - 1) % 36] * 0.5 + fine[(k * 3 + s) % 36] + fine[(k * 3 + s + 1) % 36] * 0.5 for k in range(12)])
        return c / (c.sum() + 1e-9)

    c = bass_weight * twelve(low) + (1 - bass_weight) * twelve(high)
    return c / (c.sum() + 1e-9)


def estimate_key(x: np.ndarray, profile: str = "krumhansl") -> tuple[str, str, str, float]:
    """Returns (camelot, name, alternative_camelot, confidence 0-1)."""
    c = chroma(x)
    if not np.isfinite(c).all() or c.max() <= 0:
        return "", "", "", 0.0
    major, minor = (np.array(p) for p in PROFILES[profile])
    scores = []
    for tonic in range(12):
        scores.append((float(np.corrcoef(np.roll(major, tonic), c)[0, 1]), tonic, 1))
        scores.append((float(np.corrcoef(np.roll(minor, tonic), c)[0, 1]), tonic, 0))
    scores.sort(reverse=True)

    def cam(tonic, is_major):
        return f"{CAM_MAJOR[tonic]}B" if is_major else f"{CAM_MINOR[tonic]}A"

    (r1, t1, m1), (r2, t2, m2) = scores[0], scores[1]
    conf = max(0.0, min(1.0, (r1 - r2) * 4)) * max(0.0, min(1.0, r1 * 1.4))
    return cam(t1, m1), f"{PITCHES[t1]} {'major' if m1 else 'minor'}", cam(t2, m2), round(conf, 3)


# ------------------------------------------------------- sound fingerprint


def fingerprint(x: np.ndarray) -> tuple[list[float], float]:
    """A small description of how a track sounds (brightness, bass weight, busyness, texture).
    Used only to place tracks near others that sound alike. Returns (features, energy 0-1)."""
    mag = _stft_mag(x, 2048, 1024)
    freqs = np.fft.rfftfreq(2048, 1 / SR)
    edges = np.geomspace(40, 10000, 21)
    bands = np.stack([mag[:, (freqs >= a) & (freqs < b)].mean(axis=1) for a, b in zip(edges, edges[1:])], axis=1)
    logb = np.log1p(50 * bands)
    centroid = (mag * freqs).sum(axis=1) / (mag.sum(axis=1) + 1e-9)
    flux = np.maximum(np.diff(logb, axis=0), 0).sum(axis=1)
    rms_db = 20 * np.log10(np.sqrt(np.mean(x**2)) + 1e-9)
    feat = np.concatenate([logb.mean(axis=0), logb.std(axis=0), [centroid.mean() / 1000, centroid.std() / 1000, flux.mean(), flux.std()]])
    energy = float(np.clip(0.55 * (rms_db + 28) / 20 + 0.45 * np.tanh(flux.mean() / 1.5), 0, 1))
    return [round(float(v), 4) for v in feat], round(energy, 3)


def analyse_file(path: str, duration: float = 0.0) -> Analysis:
    a = Analysis()
    if not ffmpeg():
        a.error = "FFmpeg is not installed"
        return a
    try:
        # the middle four minutes: skips beatless intros and outros
        start = max(0.0, duration * 0.5 - 120) if duration > 260 else (duration * 0.1 if duration > 60 else 0.0)
        x = decode(path, start, 240)
        a.seconds = len(x) / SR
        if a.seconds < 10:
            a.error = "too short to analyse"
            return a
        a.bpm, a.bpm_alt, a.bpm_conf = estimate_tempo(x)
        a.key, a.key_name, a.key_alt, a.key_conf = estimate_key(x)
        a.feat, a.energy = fingerprint(x)
    except Exception as e:
        a.error = f"analysis failed ({type(e).__name__}: {str(e)[:80]})"
    return a
