"""Bridge tracks: routes through YOUR collection between two tracks that will not mix directly.

Prior work: ROPE / STRAW (random playlists commuting between styles: a Brownian bridge in a music space, or paths on a
similarity graph) and graph-based transition planning (e.g. DJ-AI, Audio Mostly 2025). COLLIDE's version is small and
exhaustive: with a personal library of hundreds of tracks, every route with up to two intermediate tracks can be scored
exactly with numpy, so nothing depends on a heuristic search.

Hops are DIRECTIONAL (cost i→j ≠ j→i): the next track is stretched to the current one's tempo, and a rise in intensity is
not the same move as a fall. Difficult hops are allowed and labelled, never removed.
"""
from __future__ import annotations

import numpy as np

from ..setorder import key_penalty

LEVEL_ORDER = ["easy", "takes skill", "ambitious"]
RATIOS = [(1.0, 0.0, "same tempo"), (0.5, 0.12, "half-time"), (2.0, 0.12, "double-time"), (0.75, 0.25, "3:4 pivot"), (4 / 3, 0.25, "4:3 pivot")]


def tempo_cost(bpm: np.ndarray):
    """(cost NxN, relation index NxN). cost[i,j] for playing j after i."""
    a, b = bpm[:, None], bpm[None, :]
    best, rel = np.full(a.shape[:1] + b.shape[1:], 9.0), np.zeros((len(bpm), len(bpm)), dtype=int)
    for k, (r, pen, _) in enumerate(RATIOS):
        gap = np.abs(b * (1 / r) / np.maximum(a, 1e-6) - 1) if r != 1.0 else np.abs(b / np.maximum(a, 1e-6) - 1)
        c = np.where(gap <= 0.08, gap / 0.08 * 0.6 + pen, 1.2 + gap)  # > 8 %: a cut, allowed but expensive
        better = c < best
        best, rel = np.where(better, c, best), np.where(better, k, rel)
    return best, rel


def build(tracks: list[dict]) -> dict:
    """tracks: [{"n", "bpm", "key", "emb" (or None), "energy" (or None), "four" (or None)}]. Returns the cost model."""
    n = len(tracks)
    bpm = np.array([t["bpm"] or 0 for t in tracks], float)
    tc, rel = tempo_cost(bpm)
    keys = [t.get("key") or "" for t in tracks]
    uniq = sorted(set(keys))
    kidx = np.array([uniq.index(k) for k in keys])
    km = np.array([[key_penalty(x, y)[0] for y in uniq] for x in uniq]) if uniq else np.zeros((1, 1))
    kc = km[kidx][:, kidx]
    has = np.array([t.get("emb") is not None for t in tracks])
    if has.any():
        E = np.array([t["emb"] if t.get("emb") is not None else np.zeros(len(next(x["emb"] for x in tracks if x.get("emb") is not None))) for t in tracks], float)
        E = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)
        sim = E @ E.T
        sim[~has, :] = 0.5
        sim[:, ~has] = 0.5
    else:
        sim = np.full((n, n), 0.5)
    en = np.array([t.get("energy") if t.get("energy") is not None else np.nan for t in tracks], float)
    de = np.nan_to_num(en[None, :] - en[:, None], nan=0.0)
    four = np.array([t.get("four") if t.get("four") is not None else np.nan for t in tracks], float)
    gj = np.nan_to_num(np.abs(four[None, :] - four[:, None]), nan=0.0)
    close = np.clip((sim - 0.35) / 0.45, 0, 1)
    cost = tc + 0.5 * kc + 0.8 * (1 - close) + 2.0 * np.abs(de) + 0.4 * (gj > 0.35)
    np.fill_diagonal(cost, np.inf)
    return {"tracks": tracks, "cost": cost, "rel": rel, "sim": sim, "close": close, "de": de, "gj": gj, "tc": tc, "kc": kc}


def _hop(M, i, j) -> dict:
    w = []
    if M["tc"][i, j] > 1.0:
        w.append("tempo too far apart for a blend: cut or echo")
    if M["kc"][i, j] >= 0.6:
        w.append("keys clash: keep it short")
    if M["gj"][i, j] > 0.35:
        w.append("groove family changes")
    c = float(M["cost"][i, j])
    return {"from": M["tracks"][i]["n"], "to": M["tracks"][j]["n"], "cost": round(c, 2), "tempo": RATIOS[M["rel"][i, j]][2],
            "close": round(float(M["close"][i, j]), 2), "step": round(float(M["de"][i, j]), 2), "warnings": w,
            "level": "easy" if c < 0.9 else "takes skill" if c < 1.6 else "ambitious"}


def routes(M: dict, a: int, b: int, max_routes: int = 4, avoid: set | None = None) -> dict:
    """a, b: positions in M["tracks"]. Returns the direct hop plus diverse 1- and 2-step routes.

    Route score = the hardest hop + 0.25 × the sum (a bridge is as good as its worst step; more steps cost a little). Routes must also make
    progress in sound: each intermediate is closer to B than A was, or the route is labelled 'detour'."""
    C = M["cost"].copy()
    if avoid:
        for k in avoid:
            C[:, k] = np.inf
    n = len(C)
    sim_b = M["sim"][:, b]
    out = []
    # one intermediate
    one = np.maximum(C[a, :], C[:, b]) + 0.25 * (C[a, :] + C[:, b])
    one[[a, b]] = np.inf
    # two intermediates: A→k→l→B
    two = np.maximum(np.maximum(C[a, :][:, None], C), C[:, b][None, :]) + 0.25 * (C[a, :][:, None] + C + C[:, b][None, :])
    two[[a, b], :] = np.inf
    two[:, [a, b]] = np.inf
    np.fill_diagonal(two, np.inf)
    cands = [(float(one[k]), (k,)) for k in np.argsort(one)[:60] if np.isfinite(one[k])]
    flat = np.argsort(two, axis=None)[:200]
    cands += [(float(two.flat[f]), divmod(int(f), n)) for f in flat if np.isfinite(two.flat[f])]
    cands.sort()
    used: set = set()
    for score, mids in cands:
        if any(m in used for m in mids):
            continue  # diverse routes: no intermediate track reused
        path = [a, *mids, b]
        hops = [_hop(M, i, j) for i, j in zip(path, path[1:])]
        progress = all(sim_b[m] >= sim_b[a] - 0.02 for m in mids)
        out.append({"via": [M["tracks"][m]["n"] for m in mids], "score": round(score, 2), "hops": hops,
                    "detour": not progress, "hardest": max((h["level"] for h in hops), key=LEVEL_ORDER.index) if hops else "easy"})
        used.update(mids)
        if len(out) >= max_routes:
            break
    if out and all(len(r["via"]) == 1 for r in out):  # always offer one two-step route when there is one
        for score, mids in cands:
            if len(mids) == 2 and not any(m in used for m in mids):
                path = [a, *mids, b]
                hops = [_hop(M, i, j) for i, j in zip(path, path[1:])]
                out.append({"via": [M["tracks"][m]["n"] for m in mids], "score": round(score, 2), "hops": hops,
                            "detour": not all(sim_b[m] >= sim_b[a] - 0.02 for m in mids),
                            "hardest": max((h["level"] for h in hops), key=LEVEL_ORDER.index)})
                break
    direct = _hop(M, a, b)
    return {"direct": direct, "routes": out}


def describe(route: dict, style_of) -> str:
    """Short label: 'via UK Garage, Jungle'. style_of(n) -> top style or ''."""
    names = [s for s in (style_of(n) for n in route["via"]) if s]
    return ("via " + ", ".join(names)) if names else f"{len(route['via'])} step" + ("s" if len(route["via"]) > 1 else "")
