"""Plot twist: transitions that break exactly one DJ rule on purpose, and keep the rest tight.

A set made only of smooth blends is forgettable. These are the moves that make a room look up:
a change of gear, a floor that drops away, a jump across decades. Each twist breaks one rule
and holds the others, which is what makes it land instead of sounding like a mistake.
"""
from __future__ import annotations

from ..core import Track
from ..setorder import DEFAULT_KIT, Equipment, key_penalty, tempo_gap
from . import experiment, track_row


def _year(t: Track) -> int:
    try:
        return int(t.released[:4])
    except ValueError:
        return 0


def twists(tracks: list[Track], anchor: Track, limit: int = 20, kit: Equipment = DEFAULT_KIT):
    found = []
    for t in tracks:
        if t is anchor or not t.bpm_eff or not anchor.bpm_eff or {a for a in t.artists} & set(anchor.artists):
            continue
        kp, kname = key_penalty(anchor.camelot, t.camelot)
        gap, _ = tempo_gap(anchor.bpm_eff, t.bpm_eff)
        ratio = t.bpm_eff / anchor.bpm_eff
        for name, r in (("3:2", 1.5), ("2:3", 2 / 3), ("4:3", 4 / 3), ("3:4", 0.75)):
            off = abs(ratio / r - 1)
            if off <= 0.02 and kp <= 0.15 and kit.loops:
                how = f"Tempos lock in a {name} ratio. Loop a bar of the outgoing track, bring this in over the loop, then drop the loop."
                found.append((off + kp, t, "Gear shift", f"{kname}, {round(anchor.bpm_eff)} to {round(t.bpm_eff)} BPM", how))
        if gap <= 0.03 and kp <= 0.15:
            de = t.energy - anchor.energy
            if de <= -0.35:
                found.append((gap + kp - abs(de), t, "Trapdoor", f"{kname}, energy falls {abs(de) * 10:.0f} points", "Same speed and key, but the floor drops away. Slam it in at the end of a phrase with no build."))
            elif de >= 0.35:
                found.append((gap + kp - de, t, "Liftoff", f"{kname}, energy jumps {de * 10:.0f} points", "Same speed and key, far more intensity. Tease it under a breakdown, then swap on the drop."))
            years = abs(_year(t) - _year(anchor)) if _year(t) and _year(anchor) else 0
            if years >= 25:
                found.append((gap + kp - years / 100, t, "Time machine", f"{kname}, {years} years apart", "It blends like a neighbour but comes from another era. Let both run together longer than feels safe."))
    found.sort(key=lambda f: f[0])
    seen, rows = set(), []
    for _, t, twist, why, how in found:
        if (id(t), twist) in seen:
            continue
        seen.add((id(t), twist))
        rows.append(track_row(t, **{"Twist": twist, "Why it holds together": why, "How to play it": how, "_prev": anchor.id, "_difficulty": "hard"}))
        if len(rows) >= limit:
            break
    return rows


@experiment(
    "plot_twist",
    "Plot twist",
    "Transitions that break one rule on purpose: a gear shift, a trapdoor, a jump across decades.",
    params=[{"name": "anchor", "label": "Playing now", "type": "track"}, {"name": "limit", "label": "How many", "type": "int", "default": 20}],
    stage="prototype",
)
def run(tracks, anchor: Track, limit: int = 20, kit: Equipment = DEFAULT_KIT):
    rows = twists(tracks, anchor, int(limit), kit)
    return {
        "summary": f"{len(rows)} twists out of {anchor.display}. These are meant to be risky; rate the ones you try.",
        "columns": ["Twist", "Artist(s)", "Title", "BPM", "Key", "Why it holds together", "How to play it"],
        "rows": rows,
    }
