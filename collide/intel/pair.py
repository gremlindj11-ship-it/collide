"""What happens when you mix A into B: separate readings, a mixing plan with times, and what kind of move it is.

ease     0-100  how forgiving the blend is (tempo, key, rhythm feel, two basslines fighting)
creative 0-100  how much it changes the floor (feel contrast, tempo pivot, genre distance) WITHOUT being a train wreck
Both come with plain reasons. They are never added together.
"""
from __future__ import annotations

from ..setorder import key_penalty


def _tempo(a: float, b: float):
    """(gap, relation). Relations a DJ can actually use."""
    if not a or not b:
        return 1.0, "unknown"
    opts = [(abs(b / a - 1), "same tempo"), (abs(b * 2 / a - 1), "B is half-time of A"), (abs(b / 2 / a - 1), "B is double-time of A"),
            (abs(b * 3 / (4 * a) - 1), "3:4 pivot (A's beat = B's dotted beat)"), (abs(b * 4 / (3 * a) - 1), "4:3 pivot")]
    return min(opts)


def _feel_change(ra: dict, rb: dict) -> bool:
    """Groove family change. Uses the style model's 4/4-vs-broken reading when present (validated), else the old feel."""
    if ra.get("four") is not None and rb.get("four") is not None:
        return abs(ra["four"] - rb["four"]) > 0.35
    return ra.get("feel") != rb.get("feel")


def _swing(r: dict):
    s = r.get("swing")
    return None if s is None or s >= 95 else s  # >= 95 means the 16th grid assumption failed, not real triplet swing


def _genre_far(a: dict, b: dict, ra, rb) -> float:
    from .styles import cosine

    sim = cosine((ra or {}).get("emb"), (rb or {}).get("emb"))
    if sim is not None:  # sound similarity from the style model beats tag overlap
        return max(0.0, min(1.0, (0.8 - sim) / 0.45))
    ga, gb = set(a.get("genres") or []), set(b.get("genres") or [])
    return 1 - len(ga & gb) / len(ga | gb) if ga and gb else 0.4


def plan(a: dict, b: dict, ra: dict | None, rb: dict | None) -> dict:
    """a, b: {"bpm", "key", "genres", "seconds", "title"}; ra, rb: rhythm analysis (or None)."""
    gap, rel = _tempo(a.get("bpm") or 0, b.get("bpm") or 0)
    kp, kname = key_penalty(a.get("key") or "", b.get("key") or "")
    reasons, plan_lines, cat = [], [], []
    ease = 100.0
    # tempo
    if gap > 0.08:
        ease -= 55
        reasons.append(f"tempo {gap * 100:.0f}% apart even at half/double time: cut, echo out or loop")
    else:
        ease -= min(gap / 0.08, 1) * 25
        if rel != "same tempo":
            ease -= 10 if "time" in rel else 25
            cat.append("tempo pivot")
            reasons.append(rel)
    # key (matters less when the overlap will be short)
    ease -= kp * (25 if gap <= 0.08 else 8)
    reasons.append(kname)
    have = bool(ra and rb and not ra.get("error") and not rb.get("error"))
    if have:
        feel_a, feel_b = ra["feel"], rb["feel"]
        fchange = _feel_change(ra, rb)
        if fchange:
            ease -= 15
            cat.append("feel change")
            reasons.append(f"{feel_a} into {feel_b}")
        dd = rb["density"] - ra["density"]
        if abs(dd) > 0.2:
            ease -= 8
            reasons.append(f"drums {'busier' if dd > 0 else 'sparser'} in B")
        sa, sb = _swing(ra), _swing(rb)
        if sa is not None and sb is not None and abs(sa - sb) > 35:
            ease -= 10
            cat.append("groove clash")
            reasons.append(f"swing {sa} vs {sb}: the hats may flam if both play long")
        both_bass = ra["bass"] > 0.6 and rb["bass"] > 0.6
        # where: A's mix-out section, B's mix-in section
        a_out, b_in = ra["mix_out"], rb["mix_in"]
        a_sec = next((s for s in reversed(ra["sections"]) if s["start"] <= a_out + 0.5), ra["sections"][-1])
        b_sec = next((s for s in rb["sections"] if s["start"] >= b_in - 0.5), rb["sections"][0])
        overlap = 16 if gap > 0.03 or fchange else min(32, max(8, min(a_sec["bars"], b_sec["bars"]) // 8 * 8))
        if gap > 0.08:
            overlap = 0
        plan_lines.append(f"Bring B in from {_t(b_in)} ({b_sec['label']}, {b_sec['bars']} bars) as A reaches {_t(a_out)} ({a_sec['label']}).")
        if overlap:
            plan_lines.append(f"Overlap about {overlap} bars.")
            if both_bass:
                plan_lines.append(f"Both carry a bassline: keep B's low EQ cut, swap the bass at bar {overlap // 2 + 1} of the blend.")
        else:
            plan_lines.append("No long overlap: cut on a phrase line, or echo/loop A out.")
        if rb.get("drop") and rb["drop"] > b_in + 5:
            plan_lines.append(f"B's first full section lands at {_t(rb['drop'])}.")
        alt = [s for s in rb["sections"] if s["label"] == "break"]
        if alt and gap <= 0.08:
            plan_lines.append(f"Alternative: drop A over B's break at {_t(alt[0]['start'])} for a quick switch.")
    else:
        reasons.append("rhythm not analysed yet: tempo and key only")
    far = _genre_far(a, b, ra if have else None, rb if have else None)
    if far > 0.7:
        cat.append("cross-genre")
    creative = 15 + far * 30 + (25 if "tempo pivot" in cat else 0) + (20 if "feel change" in cat else 0) + (10 if have and abs(rb["density"] - ra["density"]) > 0.2 else 0)
    if ease < 25:
        creative *= 0.6  # a train wreck is not creative
    ease = max(0, min(100, ease))
    # easy and interesting are separate questions: a same-key blend between two scenes is both
    kind = ("easy + fresh" if ease >= 70 and creative >= 55 else "smooth" if ease >= 70 else "risky" if ease < 30
            else "creative" if creative >= 45 else "workable")
    return {"ease": round(ease), "creative": round(min(100, creative)), "kind": kind, "tags": cat, "reasons": reasons, "plan": plan_lines,
            "tempo_relation": rel, "rhythm": have}


def _t(s: float) -> str:
    s = int(round(s or 0))
    return f"{s // 60}:{s % 60:02d}"


def features(a: dict, b: dict, ra: dict | None, rb: dict | None) -> list[float]:
    """Numbers the taste model learns from. Same order always."""
    gap, rel = _tempo(a.get("bpm") or 0, b.get("bpm") or 0)
    kp, _ = key_penalty(a.get("key") or "", b.get("key") or "")
    r = ra and rb and not ra.get("error") and not rb.get("error")
    far = _genre_far(a, b, ra if r else None, rb if r else None)
    r = ra and rb and not ra.get("error") and not rb.get("error")
    return [min(gap / 0.08, 2), 1.0 if rel not in ("same tempo", "unknown") else 0.0, kp, far,
            abs(rb["density"] - ra["density"]) if r else 0.2, 1.0 if r and _feel_change(ra, rb) else 0.0,
            abs((_swing(ra) or 0) - (_swing(rb) or 0)) / 100 if r else 0.2, abs(rb["energy"] - ra["energy"]) if r else 0.2]


FEATURE_NAMES = ["tempo gap", "tempo pivot", "key distance", "genre distance", "density change", "feel change", "swing difference", "energy change"]
