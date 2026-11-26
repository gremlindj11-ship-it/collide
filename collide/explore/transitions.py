"""Directional, section-level transitions: A's exit section into B's entry section.

A→B is not B→A: the exits of A and the entries of B differ, the intensity step changes sign, and B is the track that
gets stretched to A's tempo. Nothing is thrown away for breaking a convention: ambitious options stay, with warnings
and a technique that makes them playable (cut on the phrase, echo out, drop over a break).

Sections come from COLLIDE's own 8-bar reading today (experimental). Rekordbox Phrase analysis (PSSI, readable with
pyrekordbox 0.5) will replace them when it is switched on.
"""
from __future__ import annotations

from ..intel.pair import _tempo
from ..setorder import key_penalty

EXIT_PREF = {"outro": 0.0, "break": 0.15, "build": 0.3, "main": 0.45, "intro": 0.9}
ENTRY_PREF = {"intro": 0.0, "break": 0.15, "build": 0.25, "main": 0.45, "outro": 0.9}


def _t(s) -> str:
    s = int(round(float(s or 0)))
    return f"{s // 60}:{s % 60:02d}"


def _sections(r: dict | None) -> list[dict]:
    secs = (r or {}).get("sections") or []
    out = []
    for i, s in enumerate(secs):
        end = secs[i + 1]["start"] if i + 1 < len(secs) else (r or {}).get("seconds", s["start"] + 60)
        out.append(dict(s, end=end, i=i))
    return out


def options(a: dict, b: dict, ra: dict | None, rb: dict | None, limit: int = 4) -> dict:
    """a, b: {"bpm", "key", "title"}; ra, rb: rhythm readings (+ "four" when the style model listened).

    Returns {"direction": "A→B", "options": [...]} ordered from easiest to most ambitious; nothing is dropped for
    being difficult, only for being impossible to describe (no sections)."""
    gap, rel = _tempo(a.get("bpm") or 0, b.get("bpm") or 0)
    kp, kname = key_penalty(a.get("key") or "", b.get("key") or "")
    ea, eb = _sections(ra), _sections(rb)
    groove_change = None
    if ra and rb and ra.get("four") is not None and rb.get("four") is not None:
        groove_change = abs(ra["four"] - rb["four"]) > 0.35
    if not ea or not eb:
        return {"direction": "A→B", "options": [], "tempo": rel, "key": kname,
                "note": "No sections yet: COLLIDE has not listened to both tracks."}
    exits = [s for s in ea if s["i"] >= len(ea) // 2 or s["label"] in ("outro", "break")]
    entries = [s for s in eb if s["i"] <= max(1, len(eb) // 2) or s["label"] in ("intro", "break")]
    opts = []
    for sa in exits:
        for sb in entries:
            warn, how = [], []
            diff = EXIT_PREF.get(sa["label"], 0.5) * 0.5 + ENTRY_PREF.get(sb["label"], 0.5) * 0.5
            step = sb.get("energy", 0) - sa.get("energy", 0)
            if gap > 0.08:
                diff += 1.0
                warn.append((2, f"tempo {gap * 100:.0f}% apart even at half/double time"))
                how.append("no long blend: cut on the phrase, or echo/loop A out")
                bars = 0
            else:
                diff += min(gap / 0.08, 1) * 0.3 + (0.15 if rel not in ("same tempo", "unknown") else 0)
                bars = int(min(32, max(8, min(sa.get("bars", 16), sb.get("bars", 16)) // 8 * 8)))
            diff += kp * (0.5 if gap <= 0.08 else 0.1)
            if kp >= 0.6 and gap <= 0.08:
                warn.append((1, f"{kname}: keep the overlap short or filter A's melody"))
            if sa.get("bass", 0) > 0.6 and sb.get("bass", 0) > 0.6 and bars:
                diff += 0.25
                warn.append((2, "two basslines at once"))
                how.append(f"keep B's low EQ down, swap the bass on bar {max(1, bars // 2) + 1}")
            if groove_change and sa.get("drums", 0) > 0.4 and sb.get("drums", 0) > 0.4 and bars:
                diff += 0.3
                warn.append((1, "two different grooves on top of each other"))
                how.append("keep the drum overlap to 8 bars, or bring B in over A's break")
                bars = min(bars, 8)
            if sa["label"] == "break" and gap <= 0.08:
                how.append(f"drop B's {sb['label']} over A's break")
            if not how:
                how.append(f"blend {bars} bars" if bars else "cut on the phrase")
            level = "easy" if diff < 0.6 else "takes skill" if diff < 1.1 else "ambitious"
            opts.append({"a_section": sa["label"], "a_at": sa["start"], "b_section": sb["label"], "b_at": sb["start"],
                         "bars": bars, "step": round(step, 2), "difficulty": round(diff, 2), "level": level,
                         "warnings": [w for _, w in sorted(warn, reverse=True)], "serious": any(s >= 2 for s, _ in warn),
                         "how": how,
                         "say": f"A's {sa['label']} ({_t(sa['start'])}) into B's {sb['label']} ({_t(sb['start'])})"
                                + (", lifting" if step > 0.08 else ", dropping" if step < -0.08 else "")})
    opts.sort(key=lambda o: o["difficulty"])
    keep = opts[:limit - 1]
    bold = [o for o in opts if o["level"] == "ambitious" and o not in keep]
    if bold:  # always keep one ambitious possibility visible, with its warnings
        keep.append(bold[0])
    elif len(opts) >= limit:
        keep.append(opts[limit - 1])
    return {"direction": "A→B", "options": keep, "tempo": rel, "key": kname}


def both_ways(a, b, ra, rb, limit: int = 4) -> dict:
    return {"a_to_b": options(a, b, ra, rb, limit), "b_to_a": dict(options(b, a, rb, ra, limit), direction="B→A")}
