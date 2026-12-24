"""A beat grid for tracks Rekordbox has not analysed.

Dance music is nearly always made to a fixed tempo, so one straight grid over the whole track is tried and then checked:
  * tempo: autocorrelation of the hits gives a rough value; the exact value is the one whose beats stay in step with the
    hits from the first minute to the last (a hundredth of a BPM matters: 0.05 out is a third of a beat after six minutes)
  * downbeat: five clues vote for the "one" (see find_one); how many agree is the bar confidence
  * confidence is low when separate parts of the track disagree about where the beat is (live drums, tempo changes)

fit(flux, energy, fr, lag) -> {"beats", "beat_no", "bpm", "confidence", "bar_confidence"} or None.
"""
from __future__ import annotations

import numpy as np

STEADY = 4.0  # how far the beat must stand out from chance; noise measures about 2, real tracks 6 to 64
LO, HI = 88.0, 176.0  # reported range, as in analysis.py; the other octave fits the same hits equally well


def _env(flux: np.ndarray) -> np.ndarray:
    f = flux / (np.percentile(flux, 98, axis=0) + 1e-9)
    f = np.minimum(f, 1.5)
    env = f[:, 0] + 0.7 * f[:, 1] + 0.5 * f[:, 2]
    return env - env.mean()


def _rough(env: np.ndarray, fr: float) -> list[float]:
    """Best few tempos from the autocorrelation, summed over the next 16 beats."""
    n = len(env)
    f = np.fft.rfft(env, 2 * n)
    acf = np.fft.irfft(f * np.conj(f))[:n]
    acf /= acf[0] + 1e-9
    bpms = np.arange(LO, HI, 0.1)
    comb = np.zeros_like(bpms)
    for k in range(1, 17):
        pos = 60 * fr / bpms * k
        comb += np.where(pos < n * 0.5, np.interp(pos, np.arange(n), acf), 0) / np.sqrt(k)
    out: list[float] = []
    for i in np.argsort(comb)[::-1]:
        if all(abs(bpms[i] / b - 1) > 0.03 for b in out):
            out.append(float(bpms[i]))
        if len(out) == 3:
            break
    return out


def _pulse(env: np.ndarray, t: np.ndarray, bpm) -> np.ndarray:
    """How strongly the hits repeat once per beat (complex: size = strength, angle = where the beat falls)."""
    return np.exp(-2j * np.pi * np.outer(np.atleast_1d(bpm) / 60, t)) @ env


def _exact(env: np.ndarray, fr: float, rough: float) -> tuple[float, float]:
    t = np.arange(len(env)) / fr
    step = max(1, len(env) // 12000)  # enough points for the search; the envelope is averaged, not skipped
    m = len(env) // step * step
    e, tt = env[:m].reshape(-1, step).mean(axis=1), t[:m].reshape(-1, step).mean(axis=1)
    lo, hi, best = rough * 0.99, rough * 1.01, rough
    for _ in range(3):
        b = np.linspace(lo, hi, 161)
        s = np.abs(_pulse(e, tt, b)) + 0.5 * np.abs(_pulse(e, tt, 2 * b))
        best = float(b[int(np.argmax(s))])
        w = (hi - lo) / 40
        lo, hi = best - w, best + w
    return best, float(np.abs(_pulse(e, tt, best))[0])


def _phase(env: np.ndarray, fr: float, bpm: float) -> float:
    """Time of the first beat: the shift where most of the hits land."""
    period = 60 * fr / bpm
    idx = np.arange(len(env))
    bins = ((idx % period) / period * 64).astype(int) % 64
    prof = np.bincount(bins, weights=env, minlength=64) / np.maximum(np.bincount(bins, minlength=64), 1)
    prof = np.convolve(np.r_[prof[-2:], prof, prof[:2]], [0.1, 0.2, 0.4, 0.2, 0.1], "valid")
    k = int(np.argmax(prof))
    a, b, c = prof[k - 1], prof[k], prof[(k + 1) % 64]
    off = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) < 0 else 0.0
    return ((k + 0.5 + off) / 64 * period % period) / fr


def _agree(env: np.ndarray, fr: float, bpm: float) -> float:
    """Does one straight grid explain the whole track? 1 = yes, 0 = no. Each quarter's pulse at this tempo is compared
    with the strongest pulse that quarter has at any tempo within 12%, so a part played at another tempo counts against
    the grid instead of just going quiet."""
    step = max(1, int(fr // 40))
    m = len(env) // step * step
    e = env[:m].reshape(-1, step).mean(axis=1)
    t = (np.arange(len(e)) * step + (step - 1) / 2) / fr
    near = np.linspace(bpm * 0.88, bpm * 1.12, 97)
    z, own = [], []
    for p in np.array_split(np.arange(len(e)), 4):
        here = _pulse(e[p], t[p], bpm)[0]
        z.append(here)
        own.append(max(abs(here), float(np.abs(_pulse(e[p], t[p], near)).max())))
    return float(abs(sum(z)) / (sum(own) + 1e-9))


def _changes(energy: np.ndarray, span: int) -> np.ndarray:
    """Per beat: how much the sound differs between the `span` beats after it and the `span` before. Only local peaks."""
    f = np.log(energy + 1e-4)
    f = (f - f.mean(axis=0)) / (f.std(axis=0) + 1e-9)
    n = len(f)
    c = np.vstack([np.zeros((1, f.shape[1])), np.cumsum(f, axis=0)])
    size = np.zeros(n)
    for i in range(span, n - span):
        size[i] = np.linalg.norm(c[i + span] - 2 * c[i] + c[i - span]) / span
    peaks = np.zeros(n)
    for i in range(span, n - span):
        if size[i] == size[max(0, i - 3):i + 4].max():
            peaks[i] = size[i]
    return peaks


def find_one(energy: np.ndarray, hits: np.ndarray) -> tuple[int, float]:
    """Which beat of four is the "one", from five clues that each cast a vote. Returns (offset, share of votes).

    Clues: where changes in the sound land (looking 4, 8 and 16 beats either side), claps sitting on 2 and 4, and the
    file starting on a downbeat. The first three are related, so five votes are not five independent witnesses. Measured on 35 tracks with a Rekordbox grid (docs/RESULTS.md): when four or five votes agree it
    is nearly always Rekordbox's bar too. With fewer votes it is close to a guess, so callers should not show bar marks."""
    votes = []
    for span in (4, 8, 16):
        p = _changes(energy, span) ** 2
        votes.append(int(np.argmax([p[o::4].sum() for o in range(4)])))
    h = hits / (hits.mean(axis=0) + 1e-9)
    clap = h[:, 1] + h[:, 2] - h[:, 0]
    v = [clap[o::4].mean() for o in range(4)]
    votes.append(int(np.argmax([v[(o + 1) % 4] + v[(o + 3) % 4] - v[o] - v[(o + 2) % 4] for o in range(4)])))
    votes.append(0)
    best = max(sorted(set(votes)), key=votes.count)
    return best, votes.count(best) / len(votes)


def fit(flux: np.ndarray, energy: np.ndarray, fr: float, lag: float) -> dict | None:
    env = _env(flux)
    if len(env) < 20 * fr or not np.any(env > 0):
        return None
    tries = _rough(env, fr)
    bpm = _exact(env, fr, tries[0])[0]
    whole = round(bpm)  # tracks are made at whole tempos far more often than not
    if abs(bpm - whole) < 0.04 and _agree(env, fr, whole) >= _agree(env, fr, bpm) - 0.02:
        bpm = float(whole)
    t = np.arange(len(env)) / fr
    pulse = float(np.abs(_pulse(env, t, [bpm, 2 * bpm])).max())
    if pulse < STEADY * env.std() * np.sqrt(len(env)):
        return None
    first = _phase(env, fr, bpm)
    if first + lag > 60 / bpm - 0.06:  # a track that starts right on its first beat: do not lose that beat
        first -= 60 / bpm
    beats = np.arange(first + lag, len(env) / fr + lag, 60 / bpm)
    beats[0] = max(0.0, beats[0])
    fi = np.clip(((beats - lag) * fr).astype(int), 0, len(energy) - 1)
    # median, not mean: the last hit rings a little into the next beat, which would make every change look one beat late
    per = np.array([np.median(energy[a:b], axis=0) for a, b in zip(fi[:-1], np.maximum(fi[1:], fi[:-1] + 1))])
    hits = np.array([flux[max(0, a - 3):a + 5].max(axis=0) for a in fi[:-1]])
    one, share = find_one(per, hits)
    beat_no = (np.arange(len(beats)) - one) % 4 + 1
    return {"beats": beats, "beat_no": beat_no, "bpm": round(bpm, 2), "confidence": round(_agree(env, fr, bpm), 2),
            "bar_confidence": round(share, 2)}
