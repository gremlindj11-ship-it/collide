"""Evidence about you, kept in two separate kinds that are never mixed up.

OBSERVED: what you did. History adjacency (B played after A), hot cues and memory cues, recorded-set transitions.
  It shows habits and context ("you played B after A twice"), and it is NOT approval: a played transition may have
  been a rescue, a request or an experiment that failed; a hot cue may mark a drop, not a mix point.
EXPLICIT: what you said. Works for me / not for me, the Test page answers, profile statements you confirmed.

Only EXPLICIT evidence may count as a preference in the lab. OBSERVED evidence is shown as context and may be used
for things that are about behaviour (where you usually cue, how long you usually blend) once you have confirmed that
reading in your profile.
"""
from __future__ import annotations

OBSERVED = ("played_after", "hot_cue", "memory_cue", "recorded_transition")
EXPLICIT = ("mark_good", "mark_bad", "test_answer", "profile_confirmed")


def pair_summary(a_id: str, b_id: str, history_pairs: dict, marks: dict, rb_a: dict | None, rb_b: dict | None) -> dict:
    """history_pairs: {(rbA, rbB): count} (directional); marks: {frozenset(a,b): +1/-1}; rb_*: Rekordbox records."""
    obs, exp = [], []
    ra, rb = (rb_a or {}).get("id"), (rb_b or {}).get("id")
    n_ab = history_pairs.get((ra, rb), 0) if ra and rb else 0
    n_ba = history_pairs.get((rb, ra), 0) if ra and rb else 0
    if n_ab:
        obs.append({"kind": "played_after", "text": f"you played B straight after A {n_ab}×", "count": n_ab})
    if n_ba:
        obs.append({"kind": "played_after", "text": f"you played A straight after B {n_ba}× (the other direction)", "count": n_ba})
    cues = (rb_b or {}).get("hot_cues")
    if cues:
        obs.append({"kind": "hot_cue", "text": f"B has {cues} hot cue{'s' if cues != 1 else ''} you set (where you jump in, not a rating)"})
    m = marks.get(frozenset((a_id, b_id)))
    if m:
        exp.append({"kind": "mark_good" if m > 0 else "mark_bad", "text": "you marked this pair: " + ("works for me" if m > 0 else "not for me")})
    return {"observed": obs, "explicit": exp}
