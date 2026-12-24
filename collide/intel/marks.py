"""The moments worth marking on a track, taken only from things that can be measured.

  bass out    the low end (kick and bassline, under 150 Hz) leaves for at least 4 bars
  bass in     the low end comes back; called "drop" when it was gone 8 bars or more and comes back hard
              (over 12 dB, or with clearly more hits) while the hits carry on
  mix in      the first bar with a steady beat
  mix out     where the low end leaves for the last time, if the track still has a beat to mix over after it

There is no "build" mark. The old one meant "not loud enough to be the main part", which is a guess, not a moment.
Every mark carries `size`, how many decibels the low end moved, and a confidence. A track whose bar line is uncertain
gets no marks at all: a missing mark is better than a wrong one.

marks(energy, flux, fr, lag, beats, beat_no, bar_confidence) -> {"marks": [...], "low": [bool per bar], "bars": [...]}
"""
from __future__ import annotations

import numpy as np

VERSION = 1
MIN_GAP = 4  # bars the low end must stay away to count as gone
MIN_SIZE = 6.0  # decibels
SURE_BAR = 0.8  # four of the five downbeat clues


def _bars(energy, flux, fr, lag, beats, beat_no):
    downs = np.where(np.asarray(beat_no)[: len(beats)] == 1)[0]
    first = int(downs[0]) if len(downs) else 0
    starts = np.asarray(beats, dtype=float)[first::4]
    fi = np.clip(((starts - lag) * fr).astype(int), 0, len(energy) - 1)
    low, hits = [], []
    thr = np.percentile(flux, 98, axis=0) * 0.25 + 1e-9
    for a, b in zip(fi[:-1], fi[1:]):
        b = max(b, a + 1)
        low.append(20 * np.log10(np.sqrt(np.mean(energy[a:b, 0] ** 2)) + 1e-6))
        hits.append(float((flux[a:b, 1:] > thr[1:]).any(axis=1).mean()))
    return starts[:-1], np.array(low), np.array(hits)


def _runs(on: np.ndarray) -> list[tuple[int, int, bool]]:
    out, i = [], 0
    while i < len(on):
        j = i
        while j < len(on) and on[j] == on[i]:
            j += 1
        out.append((i, j, bool(on[i])))
        i = j
    return out


def marks(energy, flux, fr, lag, beats, beat_no, bar_confidence: float = 1.0) -> dict:
    starts, low, hits = _bars(energy, flux, fr, lag, beats, beat_no)
    n = len(starts)
    if n < 16:
        return {"version": VERSION, "marks": [], "low": [], "bars": [], "note": "too short"}
    full = float(np.percentile(low, 75))
    on = low > full - MIN_SIZE
    # a fill or a single stab is not a section: close one-bar gaps, drop short bursts, then close the remaining short gaps
    for kind, longest in ((False, 1), (True, MIN_GAP - 1), (False, MIN_GAP - 1)):
        for a, b, v in _runs(on):
            if v == kind and b - a <= longest and 0 < a and b < n:
                on[a:b] = not v
    runs = _runs(on)
    out = []

    def add(kind, bar, size):
        out.append({"kind": kind, "bar": int(bar), "start": round(float(starts[bar]), 2), "size": round(float(size), 1),
                    "confidence": round(float(np.clip((size - 3) / 12, 0, 1)) * min(1.0, bar_confidence), 2)})

    busy = hits > 0.4 * np.percentile(hits, 75)
    steady = [i for i in range(n - 3) if busy[i:i + 4].all()]
    if steady:
        out.append({"kind": "mix in", "bar": steady[0], "start": round(float(starts[steady[0]]), 2), "size": None,
                    "confidence": round(0.8 * min(1.0, bar_confidence), 2)})
    for (a, b, v), (c, d, _) in zip(runs, runs[1:]):
        if d - c < MIN_GAP or b - a < MIN_GAP:
            continue
        size = abs(float(np.median(low[a:b][-8:]) - np.median(low[c:d][:8])))
        if size < MIN_SIZE:
            continue
        if v:
            last = not any(r[2] and r[1] - r[0] >= MIN_GAP for r in runs if r[0] >= c)
            add("mix out" if last and busy[c:c + 4].mean() >= 0.5 else "bass out", c, size)
        else:
            before, after = hits[max(a, b - 4):b].mean(), hits[c:c + 4].mean()
            hard = after > before * 1.15 or (size > 12 and after > before * 0.8)
            add("drop" if b - a >= 8 and hard and a > 0 else "bass in", c, size)
    out.sort(key=lambda m: (m["bar"], m["kind"] != "mix in"))
    note = ""
    if bar_confidence < SURE_BAR:
        out, note = [], "not sure where the bar starts"
    return {"version": VERSION, "marks": out, "low": [bool(v) for v in on], "bars": [round(float(s), 3) for s in starts], "note": note}
