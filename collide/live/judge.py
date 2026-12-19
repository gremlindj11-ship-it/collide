"""Timing: how well B came in against A's beat and phrase, and how long until A's next phrase line.

The grids are Rekordbox's own beatgrids (beat times in track seconds and which beat of the bar each is). Without a
grid the track's tempo is used with the first beat at 0:00, and the verdict says so.

Verdict, from how far B's bar line landed from A's bar line, in beats:
  perfect   within a quarter beat (a DJ's ear hears that as "on")
  good      within half a beat
  early / late   more than half a beat out, before or after A's bar line
Phrase: whether A was at the start of an 8-bar phrase when B came in, and the same for B. Readings come from the
deck display, which shows tenths of a second, so the verdict is good to about 50 ms: that is why "perfect" is a
quarter beat and not finer.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

PHRASE = 8  # bars
PERFECT, GOOD = 0.25, 0.5  # beats


@dataclass
class Grid:
    beats: np.ndarray  # track seconds
    beat_no: np.ndarray  # 1-4
    real: bool = True  # False when made up from the tempo

    @classmethod
    def from_bpm(cls, bpm: float, seconds: float = 900.0, first: float = 0.0) -> "Grid":
        t = np.arange(first, seconds, 60 / bpm)
        return cls(t, (np.arange(len(t)) % 4) + 1, real=False)

    def where(self, pos: float) -> tuple[float, int]:
        """(beats into the bar, 0 to <4, as a fraction; bar number from the first downbeat, 0-based) at a track position."""
        b = self.beats
        i = int(np.clip(np.searchsorted(b, pos, side="right") - 1, 0, len(b) - 2))
        frac = (pos - b[i]) / ((b[i + 1] - b[i]) or 1e-9)
        downs = np.where(self.beat_no == 1)[0]
        first = int(downs[0]) if len(downs) else 0
        k = i - first + frac  # beats since the first downbeat
        return float(k % 4), int(np.floor(k / 4))

    def beat_len(self, pos: float) -> float:
        i = int(np.clip(np.searchsorted(self.beats, pos) - 1, 0, len(self.beats) - 2))
        return float(self.beats[i + 1] - self.beats[i])


def _wrap(x: float, span: float = 4.0) -> float:
    """Into -span/2 .. span/2."""
    return (x + span / 2) % span - span / 2


def verdict(grid_a: Grid, pos_a: float, grid_b: Grid, pos_b: float, rate_a: float = 1.0) -> dict:
    """A at pos_a and B at pos_b at the same moment (B's start). Positive offset: B's bar line came after A's (late)."""
    pa, bar_a = grid_a.where(pos_a)
    pb, bar_b = grid_b.where(pos_b)
    off = _wrap(pa - pb)
    ms = off * grid_a.beat_len(pos_a) / (rate_a or 1) * 1000
    word = "perfect" if abs(off) <= PERFECT else "good" if abs(off) <= GOOD else "late" if off > 0 else "early"
    # B's nearest bar line (d beats ago, negative if just ahead) and where that line falls in A
    d = pb if pb <= 2 else pb - 4
    b_in = (bar_b + (0 if pb <= 2 else 1)) % PHRASE
    a_in = int(round((bar_a * 4 + pa - d) / 4)) % PHRASE
    phrase = "on the phrase" if a_in == 0 and b_in == 0 else (f"A at bar {a_in + 1} of {PHRASE}" + ("" if b_in == 0 else f", B at bar {b_in + 1}"))
    return {"word": word, "beats": round(off, 2), "ms": round(ms), "phrase": phrase, "on_phrase": a_in == 0 and b_in == 0,
            "a_bar": a_in + 1, "b_bar": b_in + 1, "sure": grid_a.real and grid_b.real}


def next_line(grid: Grid, pos: float, rate: float = 1.0, phrase: int = PHRASE) -> dict:
    """How long until A's next phrase line, for the edge line: bars and seconds left, and how full the phrase is (0-1)."""
    p, bar = grid.where(pos)
    beats_in = (bar % phrase) * 4 + p
    left_beats = phrase * 4 - beats_in
    secs = left_beats * grid.beat_len(pos) / (rate or 1)
    return {"bars_left": int(np.ceil(left_beats / 4 - 1e-6)), "beats_left": round(left_beats, 2), "seconds": round(secs, 2),
            "fill": round(beats_in / (phrase * 4), 3), "sure": grid.real}
