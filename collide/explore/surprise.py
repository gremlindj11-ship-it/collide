"""'Surprise me': neglected territory in your own collection, with a way to get there from where you are.

Neglected = never played, on no playlist and never marked. Territory = clusters of your collection in sound space
(k-means on the style embedding, numpy only). A cluster you rarely visit is preferred, and the idea must be reachable
from the current track by a direct hop or a bridge, so a surprise stays playable.

This is exploration, not a prediction of taste: it deliberately ignores how 'good' a track is expected to be.
"""
from __future__ import annotations

import numpy as np


def kmeans(X: np.ndarray, k: int, seed: int = 7, iters: int = 30) -> np.ndarray:
    rnd = np.random.default_rng(seed)
    C = X[rnd.choice(len(X), size=min(k, len(X)), replace=False)]
    lab = np.zeros(len(X), dtype=int)
    for _ in range(iters):
        d = ((X[:, None, :] - C[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        for j in range(len(C)):
            if (lab == j).any():
                C[j] = X[lab == j].mean(0)
    return lab


def pick(M: dict, here: int, neglected: list[bool], visited: list[float], k: int = 3, rnd=None) -> list[dict]:
    """M from bridges.build; here: index of the current track; visited: how often each track was played or chosen.

    Returns up to k ideas: [{"i", "cluster_share", "reach_cost", "why"}]."""
    rnd = rnd or np.random.default_rng()
    n = len(M["tracks"])
    has = np.array([t.get("emb") is not None for t in M["tracks"]])
    if has.sum() >= 12:
        E = np.array([t["emb"] if t.get("emb") is not None else np.zeros(len(M["tracks"][int(np.argmax(has))]["emb"])) for t in M["tracks"]], float)
        E = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)
        lab = kmeans(E, k=max(3, min(8, int(has.sum()) // 15)))
        lab[~has] = -1
    else:  # no sound model yet: territory by tempo band and groove family
        bpm = np.array([t["bpm"] or 0 for t in M["tracks"]])
        lab = np.digitize(bpm, [100, 118, 126, 134, 150])
    vis = np.asarray(visited, float)
    share = {c: float(vis[lab == c].sum() / max(1.0, vis.sum())) for c in set(lab.tolist()) if c != -1}
    # reach: direct hop or best single-bridge cost
    C = M["cost"]
    via = np.min(C[here, :][:, None] + C, axis=0)
    reach = np.minimum(C[here, :], via)
    score = []
    for i in range(n):
        if i == here or not neglected[i] or not np.isfinite(reach[i]) or lab[i] == -1:
            continue
        s = (1 - share.get(lab[i], 0)) * 2 + max(0.0, 2.5 - reach[i]) * 0.5 + rnd.random() * 0.6  # a little chance
        score.append((s, i))
    score.sort(reverse=True)
    out, seen = [], set()
    for s, i in score:
        if lab[i] in seen and len(seen) < len(share):
            continue  # one idea per territory first
        seen.add(lab[i])
        why = ["never played or listed"]
        sh = share.get(lab[i], 0)
        why.append("a part of your collection you rarely play" if sh < 0.1 else "a corner you visit sometimes")
        why.append("one step away" if C[here, i] <= reach[i] + 1e-9 else "reachable through one bridge track")
        out.append({"i": i, "cluster_share": round(sh, 3), "reach_cost": round(float(reach[i]), 2), "why": why})
        if len(out) >= k:
            break
    return out
