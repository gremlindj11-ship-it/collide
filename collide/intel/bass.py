"""Where the bassline plays, bar by bar, and where two basslines would fight in a blend.

A bar "has bass" when the low end (30-150 Hz) stays up BETWEEN the beats, not only on them. A kick alone is loud on the
beat and dies away before the next one; a bassline (rolling, off-beat, sub, acid) keeps the low end going. This is a
measurement of the audio with no genre rule in it, so it works the same for breaks, half-time and four-to-the-floor.

Beats come from Rekordbox's grid when given (same as rhythm.py), else from a tempo estimate (lower confidence).

Experimental: not yet measured against human marks. Nothing here changes the frozen recommender in pair.py.

  bass_map(path, beats, beat_no, bpm_hint) -> {"bars": [bar start seconds], "level": [0-1 per bar], "on": [bool per bar],
                                               "runs": [{"bar", "bars", "start"}], "confidence", "grid"}
  cues(m)                -> [{"kind": "bass in" | "bass out", "start", "bar", "confidence"}]
  swap(ma, mb, a_out, b_in, overlap_bars) -> where to swap the bass in an A-to-B blend, and the bars that would clash
"""
from __future__ import annotations

import numpy as np

from .rhythm import HOP, LAG, SR, _bands, _decode, estimate_grid

VERSION = 1
PHRASE = 4  # bars: basslines start and stop on 4-bar lines in nearly all dance music; smaller flickers are noise


def _per_bar(low: np.ndarray, beats: np.ndarray, beat_no: np.ndarray):
    """(bar starts, between-beat low level per bar, on-beat low level per bar) from frame-wise low-band energy."""
    fr = SR / HOP
    fi = lambda t: max(0, int((t - LAG) * fr))
    on, between = [], []
    for a, b in zip(beats[:-1], beats[1:]):
        s0, s1 = fi(a), fi(a + (b - a) * 0.2)
        m0, m1 = fi(a + (b - a) * 0.45), fi(a + (b - a) * 0.95)
        on.append(low[s0:s1].max() if s1 > s0 else 0.0)
        between.append(np.median(low[m0:m1]) if m1 > m0 else 0.0)
    on, between = np.array(on), np.array(between)
    downs = np.where(beat_no[: len(on)] == 1)[0]
    first = int(downs[0]) if len(downs) else 0
    n = (len(on) - first) // 4
    starts = [float(beats[first + 4 * j]) for j in range(n)]
    lvl_between = np.array([between[first + 4 * j: first + 4 * j + 4].mean() for j in range(n)])
    lvl_on = np.array([on[first + 4 * j: first + 4 * j + 4].mean() for j in range(n)])
    return starts, lvl_between, lvl_on


def classify(starts: list[float], between: np.ndarray, on: np.ndarray) -> dict:
    """Pure step, testable without audio: per-bar levels in, bass map out."""
    n = len(starts)
    if n < 8:
        return {"version": VERSION, "error": "too few bars"}
    ref = float(np.percentile(np.maximum(on, between), 95)) + 1e-9
    level = np.clip(between / ref, 0, 1)
    sustain = between / (on + 1e-9)
    raw = (level > 0.25) & (sustain > 0.35)
    # vote per 4-bar phrase, counted from the first downbeat
    on_bar = np.zeros(n, dtype=bool)
    for p in range(0, n, PHRASE):
        on_bar[p:p + PHRASE] = raw[p:p + PHRASE].mean() >= 0.5
    runs, i = [], 0
    while i < n:
        if on_bar[i]:
            j = i
            while j < n and on_bar[j]:
                j += 1
            runs.append({"bar": i, "bars": j - i, "start": round(starts[i], 2)})
            i = j
        else:
            i += 1
    # confidence: how far apart bass bars and bass-free bars sit (0 when the track never changes)
    if on_bar.any() and (~on_bar).any():
        gap = float(np.median(level[on_bar]) - np.median(level[~on_bar]))
        conf = float(np.clip(gap / 0.4, 0, 1))
    else:
        conf = 0.0
    return {"version": VERSION, "bars": [round(s, 3) for s in starts], "level": [round(float(v), 3) for v in level],
            "on": [bool(v) for v in on_bar], "runs": runs, "confidence": round(conf, 2)}


def bass_map(path: str, beats=None, beat_no=None, bpm_hint: float = 0.0) -> dict:
    x = _decode(path)
    if len(x) / SR < 20:
        return {"version": VERSION, "error": "too short"}
    flux, en = _bands(x)
    grid = "rekordbox"
    if beats is None or len(beats) < 16:
        if not bpm_hint:
            return {"version": VERSION, "error": "no beatgrid and no tempo"}
        beats, beat_no = estimate_grid(flux, bpm_hint)
        grid = "estimated"
    beats = np.asarray(beats, dtype=float)
    beats = beats[beats < len(x) / SR - 0.05]
    beat_no = np.asarray(beat_no, dtype=int)[: len(beats)]
    starts, between, on = _per_bar(en[:, 0], beats, beat_no)
    m = classify(starts, between, on)
    m["grid"] = grid
    if grid == "estimated" and "confidence" in m:
        m["confidence"] = round(m["confidence"] * 0.7, 2)
    return m


def cues(m: dict) -> list[dict]:
    """BASS IN where the first bassline starts (if not from the very first bar) and BASS OUT where the last one stops
    (if the track keeps playing for at least a phrase after). Nothing when the map is unsure: a missing cue beats a wrong one."""
    if not m or m.get("error") or not m["runs"] or m["confidence"] < 0.3:
        return []
    out, n = [], len(m["on"])
    first, last = m["runs"][0], m["runs"][-1]
    if first["bar"] > 0:
        out.append({"kind": "bass in", "start": first["start"], "bar": first["bar"], "confidence": m["confidence"]})
    end = last["bar"] + last["bars"]
    if end <= n - PHRASE:
        out.append({"kind": "bass out", "start": m["bars"][end], "bar": end, "confidence": m["confidence"]})
    return out


def _bar_at(m: dict, t: float) -> int:
    return int(np.searchsorted(np.array(m["bars"]) - 0.05, t, side="right") - 1)


def swap(ma: dict, mb: dict, a_out: float, b_in: float, overlap_bars: int = 32) -> dict | None:
    """A-to-B blend, A from a_out and B from b_in, bar for bar. Returns where B's bass should take over and the bars
    where both basslines would sound together if nobody touched the EQ. None when either map is missing."""
    if not ma or not mb or ma.get("error") or mb.get("error"):
        return None
    ia, ib = max(0, _bar_at(ma, a_out)), max(0, _bar_at(mb, b_in))
    clash, b_first, a_last = [], None, None
    for k in range(overlap_bars):
        pa, pb = ia + k, ib + k
        a_on = pa < len(ma["on"]) and ma["on"][pa]
        b_on = pb < len(mb["on"]) and mb["on"][pb]
        if b_on and b_first is None:
            b_first = k
        if a_on:
            a_last = k
        if a_on and b_on:
            clash.append(k)
    if b_first is None:
        at = None  # B has no bass in the blend: nothing to swap, A's bass can carry it
    elif not clash:
        at = b_first  # A's bass is already gone when B's arrives: no swap needed, just let it in
    else:
        at = (clash[0] // PHRASE) * PHRASE if clash[0] % PHRASE == 0 else (clash[0] // PHRASE + 1) * PHRASE
        at = min(at, overlap_bars - PHRASE)
    return {"swap_bar": at, "swap_b_time": None if at is None else mb["bars"][min(ib + at, len(mb["bars"]) - 1)],
            "clash_bars": clash, "needed": bool(clash), "confidence": round(min(ma["confidence"], mb["confidence"]), 2)}
