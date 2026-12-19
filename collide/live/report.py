"""After the set: how each transition went, from the set log. Private: built on this computer from your own log.

Per transition: when B came in against A's beat and phrase, how long both played, whether the tempos were matched,
and the bars where both basslines were playing (from COLLIDE's bass maps). COLLIDE cannot see your EQ, so a bass clash
here means "both tracks had a bassline here"; whether you cut one is yours to say. One tip per transition, the one
that matters most.
"""
from __future__ import annotations

import time

import numpy as np

from ..intel import bass as bassmod
from . import judge, setlog


def _mmss(s: float) -> str:
    s = int(round(max(0, s)))
    return f"{s // 60}:{s % 60:02d}"


def _grid(name: str, play: setlog.Play, grids: dict) -> judge.Grid:
    g = grids.get(name) or grids.get(play.title)
    if g is not None:
        return g
    orig = play.samples[0][2] / (play.samples[0][3] or 1) if play.samples else 120.0
    return judge.Grid.from_bpm(orig or 120.0)


def transition(a: setlog.Play, b: setlog.Play, grids: dict, maps: dict, t0: float) -> dict:
    ga, gb = _grid(a.name, a, grids), _grid(b.name, b, grids)
    pos_a = a.pos(b.start)
    rate_a = a.samples[0][3] if a.samples else 1.0
    v = judge.verdict(ga, pos_a, gb, b.cue, rate_a)
    end = min(a.end, b.end)
    overlap = max(0.0, end - b.start)
    bar_s = ga.beat_len(pos_a) * 4 / (rate_a or 1)
    bars = int(round(overlap / bar_s)) if bar_s else 0
    # tempo match over the overlap
    gaps = [abs(a.bpm_at(w) - bpm) / (a.bpm_at(w) or 1) for w, _, bpm, _ in b.samples if w <= end]
    tempo = float(np.median(gaps)) * 100 if gaps else None
    out = {"a": a.name, "b": b.name, "at": _mmss(b.start - t0), "timing": v, "overlap_bars": bars, "overlap_s": round(overlap, 1),
           "cut": overlap < 2 * bar_s, "tempo_gap_pct": None if tempo is None else round(tempo, 2)}
    ma, mb = maps.get(a.name) or maps.get(a.title), maps.get(b.name) or maps.get(b.title)
    s = bassmod.swap(ma, mb, pos_a, b.cue, max(1, bars)) if bars else None
    out["bass"] = None if s is None else {"clash_bars": len(s["clash_bars"]), "first": None if not s["clash_bars"] else s["clash_bars"][0] + 1,
                                          "swap_bar": None if s["swap_bar"] is None else s["swap_bar"] + 1, "sure": s["confidence"]}
    out["tip"] = _tip(out)
    return out


def _tip(t: dict) -> str:
    v = t["timing"]
    if t["tempo_gap_pct"] is not None and t["tempo_gap_pct"] > 0.5 and not t["cut"]:
        return f"Tempos were {t['tempo_gap_pct']:.1f}% apart while both played: match them before the blend, or cut instead."
    if v["word"] in ("early", "late"):
        return f"B came in {abs(v['beats']):.1f} beats {v['word']} ({abs(v['ms'])} ms): start it on A's bar line."
    if t["bass"] and t["bass"]["clash_bars"] >= 4:
        return (f"Both basslines played for {t['bass']['clash_bars']} bars from bar {t['bass']['first']} of the blend: "
                f"keep B's low EQ down and swap at bar {t['bass']['swap_bar']}.")
    if not v["on_phrase"]:
        return f"On the beat but off the phrase ({v['phrase']}): wait for A's next 8-bar line."
    return "Clean: on the beat, on the phrase." + (" (Tempo grid estimated, not Rekordbox's.)" if not v["sure"] else "")


def build(rows: list[dict], grids: dict | None = None, maps: dict | None = None) -> dict:
    grids, maps = grids or {}, maps or {}
    ps = setlog.plays(rows)
    if not ps:
        return {"transitions": [], "summary": "Nothing played long enough to report on."}
    t0 = ps[0].start
    ts = [transition(a, b, grids, maps, t0) for a, b in setlog.transitions(ps)]
    n = len(ts)
    on_beat = sum(1 for t in ts if t["timing"]["word"] in ("perfect", "good"))
    on_phrase = sum(1 for t in ts if t["timing"]["on_phrase"])
    clashes = sum(1 for t in ts if t["bass"] and t["bass"]["clash_bars"] >= 4)
    summary = (f"{len(ps)} tracks, {n} transition{"s" if n != 1 else ""}: {on_beat} on the beat, {on_phrase} on the phrase"
               + (f", {clashes} with two basslines together" if any(t["bass"] for t in ts) else "") + ".") if n else f"{len(ps)} tracks, no transitions."
    return {"tracks": [p.name for p in ps], "transitions": ts, "summary": summary, "length": _mmss(ps[-1].end - t0)}


def markdown(rep: dict, title: str = "") -> str:
    L = [f"# After the set{(': ' + title) if title else ''}", "", rep["summary"], ""]
    for i, t in enumerate(rep["transitions"], 1):
        v = t["timing"]
        L.append(f"## {i}. {t['a']} → {t['b']} ({t['at']})")
        L.append(f"- In: **{v['word']}** ({v['beats']:+.2f} beats), {v['phrase']}" + ("" if v["sure"] else " (grid estimated)"))
        L.append(f"- Blend: {'cut' if t['cut'] else str(t['overlap_bars']) + ' bars'}"
                 + ("" if t["tempo_gap_pct"] is None else f", tempos {t['tempo_gap_pct']:.2f}% apart"))
        if t["bass"]:
            L.append(f"- Bass: {t['bass']['clash_bars']} bars with both basslines" if t["bass"]["clash_bars"] else "- Bass: no overlap")
        L.append(f"- Tip: {t['tip']}")
        L.append("")
    L.append(f"_Made by COLLIDE on this computer, {time.strftime('%d %b %Y')}. COLLIDE cannot see your EQ or effects._")
    return "\n".join(L)
