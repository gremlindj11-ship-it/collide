"""The set log: what each deck was doing, read live from Rekordbox, one line per reading.

One source for both the live timing line and the after-set report. The deck reader (read-only, Windows UI Automation,
about 5 readings a second) appends JSON lines to a file:

  {"t": 1734638400.2, "deck": 1, "title": "...", "artist": "...", "elapsed": 63.4, "bpm": 132.0, "orig_bpm": 130.0}

  t         wall clock seconds
  elapsed   the deck's elapsed time as Rekordbox shows it (tenths of a second), in track seconds
  bpm       the deck's current tempo; orig_bpm the track's own tempo (rate = bpm / orig_bpm)

Rekordbox does not show play/pause, so a deck counts as playing while its elapsed time moves. Nothing is written to
Rekordbox; the log stays on this computer.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

MOVING = 0.04  # seconds of track time between two readings that count as "the deck is playing"
STOP_GAP = 1.5  # a deck that has not moved for this long (wall clock) has stopped


@dataclass
class Play:
    deck: int
    title: str
    artist: str
    start: float  # wall clock when the track started moving (extrapolated back to the cue)
    end: float  # wall clock of the last moving reading
    cue: float  # track position it started from (seconds)
    samples: list = field(default_factory=list)  # (wall, elapsed, bpm, rate)

    @property
    def name(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title

    def pos(self, wall: float) -> float | None:
        """Track position at a wall-clock moment, from the nearest readings. None outside the play."""
        s = self.samples
        if not s or wall < self.start - 0.05 or wall > self.end + 1.5:
            return None
        if wall <= s[0][0]:
            return self.cue + (wall - self.start) * s[0][3]
        for (w0, e0, _, r0), (w1, e1, _, _) in zip(s, s[1:]):
            if w0 <= wall <= w1:
                return e0 + (e1 - e0) * (wall - w0) / ((w1 - w0) or 1e-9)
        w, e, _, r = s[-1]
        return e + (wall - w) * r

    def bpm_at(self, wall: float) -> float:
        best = min(self.samples, key=lambda x: abs(x[0] - wall))
        return best[2]


def read(path) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue  # a half-written last line while the reader is still running
        if isinstance(r, dict) and {"t", "deck", "elapsed"} <= r.keys():
            rows.append(r)
    return sorted(rows, key=lambda r: r["t"])


def plays(rows: list[dict]) -> list[Play]:
    """Every stretch where a deck's track was moving. Scratching back and forth or a short pause stays one play."""
    out: list[Play] = []
    by_deck: dict[int, list[dict]] = {}
    for r in rows:
        by_deck.setdefault(int(r["deck"]), []).append(r)
    for deck, rs in by_deck.items():
        cur: Play | None = None
        prev = None
        for r in rs:
            title = r.get("title") or ""
            rate = (r.get("bpm") or 0) / (r.get("orig_bpm") or r.get("bpm") or 1) or 1.0
            if prev is not None and (prev.get("title") or "") != title:
                if cur:
                    out.append(cur)
                cur, prev = None, None
            if prev is not None:
                moved = r["elapsed"] - prev["elapsed"]
                if MOVING < moved < (r["t"] - prev["t"]) * 2.5 + 0.3:
                    if cur and r["t"] - cur.end > STOP_GAP:
                        out.append(cur)
                        cur = None
                    if cur is None:
                        # started somewhere between the two readings: walk back from this reading at the play rate
                        start = r["t"] - (r["elapsed"] - prev["elapsed"]) / rate
                        start = max(start, prev["t"])
                        cue = prev["elapsed"]
                        cur = Play(deck, title, r.get("artist") or "", start, r["t"], cue)
                    cur.samples.append((r["t"], r["elapsed"], r.get("bpm") or 0, rate))
                    cur.end = r["t"]
            prev = r
        if cur:
            out.append(cur)
    out = [p for p in out if p.end - p.start >= 2.0]  # a tap of play to check a cue is not a play
    return sorted(out, key=lambda p: p.start)


def transitions(ps: list[Play]) -> list[tuple[Play, Play]]:
    """(A, B) when B started on another deck while A was still playing. A cut (A stopped first) is not a blend but is
    still a transition: B starts within 3 seconds of A stopping."""
    out = []
    for b in ps:
        live = [a for a in ps if a.deck != b.deck and a.start < b.start and a.end > b.start - 3]
        if live:
            out.append((max(live, key=lambda a: a.start), b))
    return out
