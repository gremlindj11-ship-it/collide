"""The assist dial. HOW MUCH help you get; independent of WHERE you want to take the music (Flow/Lift/Twist/Reset).

Inspired by game assists (aim assist, accessibility menus), with one deliberate difference from dynamic difficulty
adjustment: nothing changes behind your back. You choose the level; the five dimensions under it are hidden unless
you open "Customise".

The policy is a pure function: same candidates + same settings → same output. It only re-orders, annotates and trims
explanations. It never removes an idea for being ambitious; guardrails add warnings.
"""
from __future__ import annotations

LEVELS = ("off", "spotter", "copilot", "explorer")
DEFAULTS = {
    "off":      {"guardrails": "none",    "steering": 0.0, "reach": "any",  "explanation": "none", "initiative": "ask"},
    "spotter":  {"guardrails": "serious", "steering": 0.3, "reach": "near", "explanation": "line", "initiative": "ask"},
    "copilot":  {"guardrails": "all",     "steering": 1.0, "reach": "any",  "explanation": "full", "initiative": "on_load"},
    "explorer": {"guardrails": "serious", "steering": 1.0, "reach": "far",  "explanation": "full", "initiative": "propose"},
}
CHOICES = {"guardrails": ("none", "serious", "all"), "reach": ("near", "any", "far"), "explanation": ("none", "line", "full"),
           "initiative": ("ask", "on_load", "propose")}


def settings(level: str, custom: dict | None = None) -> dict:
    s = dict(DEFAULTS.get(level, DEFAULTS["copilot"]), level=level if level in LEVELS else "copilot")
    for k, v in (custom or {}).items():
        if k == "steering":
            try:
                s[k] = max(0.0, min(1.0, float(v)))
            except (TypeError, ValueError):
                pass
        elif k in CHOICES and v in CHOICES[k]:
            s[k] = v
    return s


def apply(cands: list[dict], s: dict) -> list[dict]:
    """cands: ideas in the frozen recommender's order for the chosen intention, each with
    {"close" (0-1 or None), "bpm_gap" (0-1), "warnings": [(severity, text)], "why": [...], "links": [...], "changes": {}}.

    Returns new dicts (inputs untouched) with "shown_warnings", trimmed explanations and an "assist" note."""
    n = len(cands)
    scored = []
    for rank, c in enumerate(cands):
        base = 1 - 0.6 * rank / max(1, n - 1) if n > 1 else 1.0    # the frozen ranking as a prior (1 = its first choice)
        neutral = 1 - min(1.0, c.get("bpm_gap", 0.0) / 0.08)       # no opinion: just closest tempo
        sc = s["steering"] * base + (1 - s["steering"]) * neutral
        close = c.get("close")
        if close is not None:
            if s["reach"] == "near":
                sc += 0.4 * close
            elif s["reach"] == "far":
                sc += 0.5 * (1 - close) if c.get("links") or c.get("changes", {}).get("tempo") not in (None, "unknown") else 0
        scored.append((sc, rank, c))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out = []
    for sc, rank, c in scored:
        d = dict(c)
        ws = c.get("warnings") or []
        d["shown_warnings"] = ([] if s["guardrails"] == "none" else
                               [t for sev, t in ws if sev >= 2] if s["guardrails"] == "serious" else [t for _, t in ws])
        if s["explanation"] == "none":
            d["why"], d["links"], d["changes"] = [], [], {}
        elif s["explanation"] == "line":
            d["why"] = (c.get("why") or [])[:2]
            d["changes"] = {}
        d["baseline_rank"] = rank + 1
        out.append(d)
    return out
