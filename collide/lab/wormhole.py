"""Wormhole: the smoothest chain of blends between two tracks that seem incompatible."""
from __future__ import annotations

import heapq

from ..core import Track
from ..setorder import LEVELS, difficulty, tempo_gap, transition
from . import chain_rows, experiment


def wormhole(tracks: list[Track], start: Track, end: Track, allowed=("easy", "medium", "hard"), hop_cost: float = 0.3):
    """Dijkstra over the transition graph.

    First tries a route using only transitions of the allowed difficulty, then any blend
    (tempo within 8%, half/double time included), then anything including cuts.
    Returns (path, which_attempt) where which_attempt is 0, 1 or 2.
    """
    by_id = {id(t): t for t in tracks}

    def ok(u: Track, v: Track, attempt: int) -> bool:
        if attempt == 0:
            return difficulty(u, v) in allowed
        if attempt == 1:
            return tempo_gap(u.bpm_eff, v.bpm_eff)[0] <= 0.08
        return True

    for attempt in (0, 1, 2):
        dist, prev = {id(start): 0.0}, {}
        heap = [(0.0, id(start))]
        while heap:
            d, u = heapq.heappop(heap)
            if u == id(end):
                path = [end]
                while id(path[-1]) in prev:
                    path.append(by_id[prev[id(path[-1])]])
                return path[::-1], attempt
            if d > dist.get(u, 1e18):
                continue
            for v in tracks:
                if id(v) == u or not ok(by_id[u], v, attempt):
                    continue
                nd = d + transition(by_id[u], v)[0] + hop_cost
                if nd < dist.get(id(v), 1e18):
                    dist[id(v)], prev[id(v)] = nd, u
                    heapq.heappush(heap, (nd, id(v)))
    return [start, end], 2


@experiment(
    "wormhole",
    "Wormhole",
    "Pick two tracks that should not go together. Finds the smoothest route between them through your collection.",
    params=[{"name": "start", "label": "From", "type": "track"}, {"name": "end", "label": "To", "type": "track"}],
    stage="working",
)
def run(tracks, start: Track, end: Track, level: str = "blend"):
    path, attempt = wormhole(tracks, start, end, LEVELS.get(level, LEVELS["blend"]))
    summary = f"{len(path)} tracks, {len(path) - 1} transitions."
    if attempt == 1:
        summary += " No route exists at your level, so this one includes harder blends."
    elif attempt == 2:
        summary += " No all-blend route exists, so this one includes cuts."
    return {"summary": summary, "columns": ["Artist(s)", "Title", "BPM", "Key", "Mix in from previous"], "rows": chain_rows(path)}
