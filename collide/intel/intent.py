"""Where do you want to take the room? Four intentions, each built from measured characteristics, explained in words.

  flow   keep the groove and atmosphere: close in sound (style embedding), same groove family, similar energy
  lift   raise intensity but stay connected: busier drums / more bass / more energy, still close in sound
  twist  change rhythm, genre or texture, with one real link kept (tempo relation, key, or energy)
  reset  make room: less energy and density, still connected, so you can build again

Grounding: Vande Veire & De Bie (2018) frame track choice as trading innovation against continuity; Kim et al. (ISMIR
2020) found DJs mostly keep tempo and key changes small; album-sequencing studies (2024) find energy tends to alternate.
Energy and similarity are compared as positions within YOUR library, not absolute numbers. Nothing here is a verdict:
intentions only order suggestions, and each comes with the reasons.
"""
from __future__ import annotations

from bisect import bisect_left

INTENTS = ("flow", "lift", "twist", "reset")


class Context:
    """Library-relative scales, so 'more energy' means more than your usual, not more than an arbitrary number."""

    def __init__(self, rhythms: list[dict], sims: list[float] | None = None):
        self.energy = sorted(r["energy"] for r in rhythms if r and "energy" in r)
        self.density = sorted(r["density"] for r in rhythms if r and "density" in r)
        self.bass = sorted(r["bass"] for r in rhythms if r and "bass" in r)
        self.sims = sorted(sims or [])

    @staticmethod
    def _pct(arr, v):
        return bisect_left(arr, v) / max(1, len(arr) - 1) if arr else 0.5

    def lift(self, ra: dict, rb: dict) -> float:
        """-1..1: how much more intense B is than A, against your library's spread."""
        parts = [self._pct(self.energy, rb["energy"]) - self._pct(self.energy, ra["energy"]),
                 self._pct(self.density, rb["density"]) - self._pct(self.density, ra["density"]),
                 0.5 * (self._pct(self.bass, rb["bass"]) - self._pct(self.bass, ra["bass"]))]
        return sum(parts) / 2.5

    def closeness(self, sim: float | None) -> float | None:
        return None if sim is None else (self._pct(self.sims, sim) if self.sims else max(0.0, min(1.0, (sim - 0.35) / 0.45)))


def _words_close(c):
    return "very close in sound" if c >= 0.85 else "close in sound" if c >= 0.6 else "a different sound" if c < 0.3 else "related sound"


def describe(plan: dict, ra: dict | None, rb: dict | None, sim: float | None, ctx: Context) -> dict:
    """Ranking keys for the four intentions plus plain reasons. plan comes from pair.plan()."""
    ease = plan["ease"] / 100
    have = bool(ra and rb)
    close = ctx.closeness(sim)
    up = ctx.lift(ra, rb) if have else 0.0
    fa, fb = (ra or {}).get("four"), (rb or {}).get("four")
    groove_jump = abs(fa - fb) if fa is not None and fb is not None else None
    why = []
    if close is not None:
        why.append(_words_close(close))
    if have:
        why.append("more intense" if up > 0.12 else "calmer" if up < -0.12 else "similar intensity")
    if groove_jump is not None and groove_jump > 0.35:
        why.append("4/4 into broken" if fa > fb else "broken into 4/4")
    links = [r for r in plan.get("reasons", []) if r and "apart" not in r and ("same key" in r or "compatible" in r or "half" in r or "double" in r or "pivot" in r)]
    evidence = close is not None or groove_jump is not None  # without listening, a 'twist' would be a guess
    c = close if close is not None else 0.5
    gj = groove_jump or 0.0
    steady = abs(up) <= 0.12 and gj <= 0.35 and (close is None or close >= 0.5)
    k = {
        "flow": (0.45 * ease + 0.40 * c - 0.6 * abs(up) - 0.3 * gj) if steady else -1,
        "lift": (0.35 * ease + 0.30 * c + 1.2 * min(up, 0.5)) if up > 0.12 and c >= 0.3 else -1 + up,
        "twist": (0.5 * (1 - c) + 0.35 * gj + 0.35 * ease + (0.1 if "tempo pivot" in plan.get("tags", []) else 0)) if evidence and ease >= 0.35 and (c < 0.6 or gj > 0.35) else -1,
        "reset": (0.35 * ease + 0.30 * c + 1.2 * min(-up, 0.5)) if up < -0.12 and c >= 0.3 else -1 - up,
    }
    fits = [i for i in INTENTS if k[i] > 0] if have else []  # nothing claimed without measurements
    changes = {}
    if have:
        changes["energy"] = "raised" if up > 0.12 else "lowered" if up < -0.12 else "kept"
    if groove_jump is not None:
        changes["rhythm"] = "transformed" if groove_jump > 0.35 else "same family"
    if close is not None:
        changes["sound"] = "kept" if close >= 0.6 else "related" if close >= 0.3 else "new"
    rel = plan.get("tempo_relation", "")
    changes["tempo"] = "kept" if rel == "same tempo" else rel if rel and rel != "unknown" else "unknown"
    return {"keys": {i: round(v, 4) for i, v in k.items()}, "fits": fits, "changes": changes, "why": why, "links": links[:2],
            "close": None if close is None else round(close, 2), "lift": round(up, 2)}
