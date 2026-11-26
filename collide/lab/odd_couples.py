"""Odd couples: pairs that should mix cleanly but come from different musical worlds.

Most recommenders reward similarity. This one keeps the mixing rules (tempo, key, energy)
and then looks for the pairs with the LEAST in common on paper: no shared genre tags,
different artists, and ideally decades apart. Metadata only for now; see docs/EXPERIMENTS.md
for the audio-based version.
"""
from __future__ import annotations

from ..core import Track, norm
from ..setorder import key_penalty, tempo_gap
from . import experiment, track_row


def _year(t: Track) -> int:
    try:
        return int(t.released[:4])
    except ValueError:
        return 0


def odd_couples(tracks: list[Track], anchor: Track | None = None, limit: int = 30):
    artists = {id(t): {norm(a) for a in t.artists} for t in tracks}
    genres = {id(t): set(t.genres) for t in tracks}
    found = []
    for i, a in enumerate(tracks):
        for b in tracks[i + 1 :]:
            if anchor is not None and a is not anchor and b is not anchor:
                continue
            ga, gb = genres[id(a)], genres[id(b)]
            if not ga or not gb or ga & gb or artists[id(a)] & artists[id(b)]:
                continue
            gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
            if gap > 0.04:
                continue
            kp, kname = key_penalty(a.camelot, b.camelot)
            if kp > 0.15:
                continue
            years = abs(_year(a) - _year(b)) if _year(a) and _year(b) else 0
            smooth = gap / 0.04 + kp + abs(a.energy - b.energy)
            found.append((smooth - min(years, 40) / 40, a, b, gap, half, kname, years))
    found.sort(key=lambda f: f[0])
    used: dict[int, int] = {}
    rows = []
    for _, a, b, gap, half, kname, years in found:
        if anchor is None and (used.get(id(a), 0) >= 2 or used.get(id(b), 0) >= 2):
            continue
        used[id(a)] = used.get(id(a), 0) + 1
        used[id(b)] = used.get(id(b), 0) + 1
        why = f"{kname}, tempo {gap * 100:.0f}% apart" + (", half-time" if half else "") + (f", {years} years apart" if years >= 8 else "")
        worlds = f"{', '.join(a.genres[:2])}  x  {', '.join(b.genres[:2])}"
        rows.append(track_row(a, **{"Pairs with": b.display, "_id2": b.id, "Worlds": worlds, "Why it works": why}))
        if len(rows) >= limit:
            break
    return rows


@experiment(
    "odd_couples",
    "Odd couples",
    "Pairs that blend on tempo and key but share no genre tags or artists. The opposite of 'more of the same'.",
    params=[
        {"name": "anchor", "label": "Only pairs for this track (optional)", "type": "track", "optional": True},
        {"name": "limit", "label": "How many", "type": "int", "default": 30},
    ],
    stage="prototype",
)
def run(tracks, anchor: Track | None = None, limit: int = 30):
    rows = odd_couples(tracks, anchor, int(limit))
    return {
        "summary": f"{len(rows)} pairs. Uses Spotify's tempo, key and genre tags, so audition before trusting.",
        "columns": ["Artist(s)", "Title", "BPM", "Key", "Pairs with", "Worlds", "Why it works"],
        "rows": rows,
    }
