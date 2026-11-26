"""Roulette: a practice challenge from your own crate.

Deals a start track and a destination pitched at your level. Try to connect them yourself,
then compare with the route COLLIDE found. Training, not automation.
"""
from __future__ import annotations

import random

from ..setorder import LEVELS, tempo_gap
from . import chain_rows, experiment
from .wormhole import wormhole

# how far apart (in tempo) the two dealt tracks should be at each level
SPREAD = {"flow": (0.0, 0.06), "blend": (0.06, 0.15), "collision": (0.15, 0.40), "chaos": (0.25, 9.0)}


@experiment(
    "roulette",
    "Roulette",
    "A practice challenge: two tracks from your crate, pitched at your level. Get from one to the other.",
    params=[{"name": "hops", "label": "Tracks in between (at most)", "type": "int", "default": 3}],
    stage="prototype",
)
def run(tracks, hops: int = 3, level: str = "blend"):
    usable = [t for t in tracks if t.bpm_eff and t.camelot]
    lo, hi = SPREAD.get(level, SPREAD["blend"])
    rnd = random.Random()
    for _ in range(400):
        a, b = rnd.sample(usable, 2)
        gap = tempo_gap(a.bpm_eff, b.bpm_eff)[0]
        if not lo <= gap <= hi:
            continue
        path, attempt = wormhole(usable, a, b, LEVELS.get(level, LEVELS["blend"]))
        if attempt == 0 and 2 <= len(path) <= int(hops) + 2:
            rows = chain_rows(path)
            return {
                "summary": f"Challenge: get from '{a.display}' to '{b.display}'. Try it on your decks before reading the route below.",
                "columns": ["Artist(s)", "Title", "BPM", "Key", "Mix in from previous"],
                "rows": rows,
            }
    return {"summary": "Could not deal a fair challenge at this level from this crate. Try a different level.", "columns": [], "rows": []}
