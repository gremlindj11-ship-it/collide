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


ANSWERS = {"workable": ("easy", "skill", "no"), "inspiring": ("dull", "fine", "exciting"), "thought": ("yes", "no")}


def categories(ans: dict) -> dict:
    """Round-2 answers → the four things we want to tell apart. Serendipity = unexpected AND useful."""
    w, i, t = ans.get("workable"), ans.get("inspiring"), ans.get("thought")
    if not (w and i and t):
        return {}
    return {"workable": w != "no", "inspiring": i == "exciting", "predictable": t == "yes" and i != "exciting",
            "surprising": t == "no" and i == "exciting" and w != "no"}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact binomial p for wins vs losses (ties dropped)."""
    from math import comb

    n = wins + losses
    if not n:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def clean(raw: dict) -> dict:
    """Only the fields the page may set."""
    marks = [m for m in raw.get("marks", []) if m in MARKS]
    kind = raw.get("kind") if raw.get("kind") in KINDS else "manual"

    def num(v):
        try:
            return None if v in (None, "") else round(float(v), 2)
        except (TypeError, ValueError):
            return None

    ans = {k: raw.get("answers", {}).get(k) for k in ANSWERS if (raw.get("answers") or {}).get(k) in ANSWERS[k]}
    rec = {"kind": kind, "marks": marks, "note": str(raw.get("note", ""))[:1000], "rank": num(raw.get("rank")),
           "manual_out": num(raw.get("manual_out")), "manual_in": num(raw.get("manual_in"))}
    if ans:
        rec.update(answers=ans, round=2)
    pos = num(raw.get("position"))
    if pos is not None:
        rec["position"] = int(pos)
    return rec


def save(path: Path, rec: dict) -> dict:
    rec = dict(rec, at=int(time.time()))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def load_all(path: Path) -> list[dict]:
    """Every saved judgement, repeats included, oldest first."""
    out = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return sorted(out, key=lambda r: r.get("at", 0))


def _key(r: dict):
    return ((r.get("a") or {}).get("title"), (r.get("b") or {}).get("title"), r.get("kind"), r.get("intent"))


def repeats(all_recs: list[dict]) -> dict:
    """Test-retest: pairs judged more than once (round 2 answers). Agreement per question."""
    groups: dict = {}
    for r in all_recs:
        if r.get("answers"):
            groups.setdefault(_key(r), []).append(r["answers"])
    rep = {k: v for k, v in groups.items() if len(v) > 1}
    agree = {q: [len({x.get(q) for x in v}) == 1 for v in rep.values()] for q in ANSWERS}
    return {"pairs": len(rep), "agreement": {q: (sum(a), len(a)) for q, a in agree.items()}}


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
        if k != "version" and not k.startswith("_"):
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
    r2 = [r for r in tests if r.get("answers")]
    if r2:
        L += ["", "### Round 2: workable, inspiring, predictable, surprising", "",
              "Latest judgement per idea. 95% Wilson intervals. Surprising = you would not have thought of it AND exciting AND workable (serendipity).", "",
              "| Source | Judged | Workable | Inspiring | Predictable | Surprising |", "|---|---|---|---|---|---|"]
        groups = {}
        for r in r2:
            for src in (r.get("sources") or [r.get("source") or ("collide" if r["kind"] != "blind" else "unknown")]):
                groups.setdefault(src, []).append(categories(r["answers"]))
        for src, cs in groups.items():
            cs = [c for c in cs if c]
            n = len(cs)
            cell = lambda key: (lambda k: f"{k}/{n} ({round(100 * k / n)}%, {round(100 * wilson(k, n)[0])}–{round(100 * wilson(k, n)[1])}%)")(sum(c[key] for c in cs)) if n else "–"
            L.append(f"| {SOURCE_NAMES.get(src, src)} | {n} | {cell('workable')} | {cell('inspiring')} | {cell('predictable')} | {cell('surprising')} |")
        # paired by seed: does COLLIDE beat each baseline on the SAME seeds?
        by_seed: dict = {}
        for r in r2:
            if r["kind"] != "blind":
                continue
            c = categories(r["answers"])
            for src in r.get("sources") or []:
                by_seed.setdefault((r.get("a") or {}).get("title"), {}).setdefault(src, []).append(c.get("surprising", False))
        if by_seed:
            L += ["", "Matched seeds (surprising rate, COLLIDE vs each baseline on the same seed tracks; sign test, ties dropped):", ""]
            for base in ("keybpm", "sound", "rbrule"):
                w = l = t = 0
                for d in by_seed.values():
                    if "collide" in d and base in d:
                        x, y = sum(d["collide"]) / len(d["collide"]), sum(d[base]) / len(d[base])
                        w, l, t = w + (x > y), l + (x < y), t + (x == y)
                if w + l + t:
                    L.append(f"- vs {SOURCE_NAMES[base]}: COLLIDE better on {w} seeds, worse on {l}, equal on {t} (p = {sign_test(w, l):.2f})")
        pos = [r for r in r2 if r.get("position") is not None]
        if len(pos) >= 10:
            first = [categories(r["answers"]).get("inspiring", False) for r in pos if r["position"] <= 1]
            later = [categories(r["answers"]).get("inspiring", False) for r in pos if r["position"] > 1]
            if first and later:
                L.append(f"- Position check: inspiring {round(100 * sum(first) / len(first))}% for ideas shown first or second, "
                         f"{round(100 * sum(later) / len(later))}% further down (order is randomised, so a big gap means fatigue or anchoring).")
    rep = context.get("_repeats")
    if rep and rep["pairs"]:
        L += ["", f"Repeat judgements: {rep['pairs']} ideas judged more than once. Agreement: "
              + ", ".join(f"{q} {a}/{n}" for q, (a, n) in rep["agreement"].items()) + ". Rates above use the latest judgement only."]
    sess = context.get("_sessions") or []
    if sess:
        L += ["", "### Session reflection", "",
              "**Adapted exploratory questionnaire** (four items inspired by the Creativity Support Index: exploration, expressiveness, "
              "enjoyment, results worth effort; 0–10). **This is not the validated CSI**, and the scores are not comparable with published CSI scores.", ""]
        for q in ("exploration", "expressiveness", "enjoyment", "worth"):
            v = [x[q] for x in sess if isinstance(x.get(q), (int, float))]
            if v:
                L.append(f"- {q}: mean {sum(v) / len(v):.1f} (n = {len(v)})")
        notes = [x.get("note") for x in sess if x.get("note")]
        L += [f"- \"{n}\"" for n in notes[-5:]]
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
        if r.get("answers"):
            an = r["answers"]
            cats = [k for k, v in categories(an).items() if v]
            L.append(f"- **Your answers:** workable {an.get('workable')}, inspiring {an.get('inspiring')}, thought of it {an.get('thought')}"
                     + (f" → {', '.join(cats)}" if cats else "") + (f" · **Why:** {r['note']}" if r.get("note") else ""))
        else:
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
