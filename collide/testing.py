"""Structured listening tests: try an intention on real tracks, audition, mark, say why, and export a report.

Each saved test is one line in tests.jsonl (data folder), carrying a snapshot of what COLLIDE knew at the time: track
names, the measured readings, the recommendation and its reasons, the suggested mix points, your marks, your points
and your note. The report is plain Markdown, ready to paste into another assistant for review. Nothing leaves your
computer unless you send it.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path

MARKS = ("good", "bad", "predictable", "interesting")
KINDS = ("flow", "lift", "twist", "reset", "tempo", "cross", "blind", "manual")
SOURCE_NAMES = {"collide": "COLLIDE (intention)", "keybpm": "Baseline: BPM + key only", "sound": "Baseline: sounds most alike",
                "rbrule": "Baseline: Rekordbox-style rule (shared genre tag, BPM within 6%, compatible key)"}


def _t(s) -> str:
    if s is None:
        return "–"
    s = int(round(float(s)))
    return f"{s // 60}:{s % 60:02d}"


def snapshot(t, r: dict | None) -> dict:
    """What COLLIDE knew about one track, kept small."""
    d = {"title": t.title, "artist": t.artist, "bpm": round(t.bpm_eff, 1) if t.bpm_eff else None, "key": t.camelot or None,
         "key_source": t.key_source}
    if r:
        d.update(styles=[s for s, _ in (r.get("styles") or [])][:4], four=r.get("four"), energy=r.get("energy"),
                 density=r.get("density"), bass=r.get("bass"), mix_in=r.get("mix_in"), mix_out=r.get("mix_out"))
    return d


def clean(raw: dict) -> dict:
    """Only the fields the page may set."""
    marks = [m for m in raw.get("marks", []) if m in MARKS]
    kind = raw.get("kind") if raw.get("kind") in KINDS else "manual"

    def num(v):
        try:
            return None if v in (None, "") else round(float(v), 2)
        except (TypeError, ValueError):
            return None

    return {"kind": kind, "marks": marks, "note": str(raw.get("note", ""))[:1000], "rank": num(raw.get("rank")),
            "manual_out": num(raw.get("manual_out")), "manual_in": num(raw.get("manual_in"))}


def save(path: Path, rec: dict) -> dict:
    rec = dict(rec, at=int(time.time()))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def load(path: Path) -> list[dict]:
    out = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    # a later save of the same pair and kind replaces the earlier one
    last = {}
    for r in out:
        last[(r.get("a", {}).get("title"), r.get("b", {}).get("title"), r.get("kind"), r.get("intent"))] = r
    return sorted(last.values(), key=lambda r: r.get("at", 0))


PROMPT = """You are an independent, blunt product critic and experienced DJ reviewing COLLIDE, a free companion app
for Rekordbox that suggests next tracks by intention (Flow keeps the groove, Lift raises energy, Twist changes rhythm or
genre with one real link, Reset makes room). Below are my real listening tests. For each intention, judge from my marks
and notes whether the recommendations are musically useful, what pattern of mistakes you see, and the single most
valuable fix. Then give the top 3 improvements overall, anything to cut, and whether the time saved over Rekordbox alone
looks real. Do not assume house/techno rules: my music is underground electronic, acid, bass, breaks, jungle, Latin,
club and experimental."""


def report(tests: list[dict], context: dict) -> str:
    L = ["# COLLIDE listening test report", "", f"_{time.strftime('%d %b %Y %H:%M')} · COLLIDE {context.get('version', '?')}_", "",
         "## Prompt for the reviewer", "", PROMPT, "", "## Context", ""]
    for k, v in context.items():
        if k != "version":
            L.append(f"- {k}: {v}")
    L += ["", "## Summary", ""]
    if not tests:
        L.append("No tests saved yet.")
        return "\n".join(L) + "\n"
    L.append("| Test | Tried | Good | Bad | Predictable | Interesting | Good rate |")
    L.append("|---|---|---|---|---|---|---|")
    by = {}
    for r in tests:
        by.setdefault(r["kind"], []).append(r)
    for k in KINDS:
        rs = by.get(k)
        if not rs:
            continue
        c = Counter(m for r in rs for m in r.get("marks", []))
        judged = c["good"] + c["bad"]
        rate = f"{round(100 * c['good'] / judged)}% of {judged}" if judged else "–"
        L.append(f"| {k} | {len(rs)} | {c['good']} | {c['bad']} | {c['predictable']} | {c['interesting']} | {rate} |")
    blind = [r for r in tests if r["kind"] == "blind"]
    if blind:
        L += ["", "### Blind comparison (sources hidden while marking)", "",
              "| Source | Ideas marked | Good | Bad | Predictable | Interesting | Good rate |", "|---|---|---|---|---|---|---|"]
        for src, name in SOURCE_NAMES.items():
            rs = [r for r in blind if src in (r.get("sources") or [])]
            if not rs:
                continue
            c = Counter(m for r in rs for m in r.get("marks", []))
            judged = c["good"] + c["bad"]
            L.append(f"| {name} | {len(rs)} | {c['good']} | {c['bad']} | {c['predictable']} | {c['interesting']} | "
                     + (f"{round(100 * c['good'] / judged)}% of {judged}" if judged else "–") + " |")
        L += ["", "An idea picked by two sources counts for both. With fewer than about 20 marks per source, differences of"
                  " 10–20 points are within chance."]
    pts = [r for r in tests if r.get("manual_in") is not None and (r.get("b") or {}).get("mix_in") is not None]
    if pts:
        diffs = [abs(r["manual_in"] - r["b"]["mix_in"]) for r in pts]
        L += ["", f"Mix-in points: you moved COLLIDE's suggestion in {len(pts)} tests; median difference "
                  f"{sorted(diffs)[len(diffs) // 2]:.0f} s, within 8 s in {sum(d <= 8 for d in diffs)} of them."]
    L += ["", "## Tests", ""]
    for i, r in enumerate(tests, 1):
        a, b = r.get("a", {}), r.get("b", {})
        head = f"BLIND ({r.get('intent', '?')}; source: {', '.join(SOURCE_NAMES.get(x, x) for x in r.get('sources') or [])})" if r["kind"] == "blind" else r["kind"].upper()
        L.append(f"### {i}. {head}: {a.get('artist', '')} – {a.get('title', '')} → {b.get('artist', '')} – {b.get('title', '')}")
        L.append("")
        L.append(f"- **Your marks:** {', '.join(r.get('marks') or []) or 'none'}" + (f" · **Why:** {r['note']}" if r.get("note") else ""))
        for lab, s in (("A", a), ("B", b)):
            bits = [f"{s.get('bpm') or '?'} BPM", f"key {s.get('key') or '?'}"]
            if s.get("styles"):
                bits.append("sounds like " + ", ".join(s["styles"]))
            if s.get("four") is not None:
                bits.append(f"4/4↔broken {round(s['four'] * 100)}")
            if s.get("energy") is not None:
                bits.append(f"energy {round(s['energy'] * 100)}, drums {round((s.get('density') or 0) * 100)}, bass {round((s.get('bass') or 0) * 100)}")
            L.append(f"- {lab}: " + " · ".join(bits))
        rec = r.get("rec") or {}
        if rec:
            why = ", ".join(rec.get("why") or []) or "–"
            L.append(f"- COLLIDE said: {why}" + (f" · link: {', '.join(rec['links'])}" if rec.get("links") else "")
                     + f" · {rec.get('kind', '')}, tempo: {rec.get('tempo', '')}" + (f" · rank {int(r['rank'])}" if r.get("rank") else ""))
            if rec.get("plan"):
                L.append(f"- Plan: {' '.join(rec['plan'])}")
        if r.get("manual_in") is not None or r.get("manual_out") is not None:
            L.append(f"- Points: suggested A out {_t(a.get('mix_out'))} / B in {_t(b.get('mix_in'))}; yours A out {_t(r.get('manual_out'))} / B in {_t(r.get('manual_in'))}")
        L.append("")
    return "\n".join(L) + "\n"
