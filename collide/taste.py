"""Learning which transitions YOU like, from your own decisions.

Evidence: your good/bad marks (strong) and back-to-back pairs in Rekordbox's play history (weak, positive only).
Model: logistic regression on 8 transition features (intel/pair.features), refitted from scratch whenever a mark
is added, so it is always explainable and never drifts. It is only used once there are at least 8 marks, and its
influence grows slowly with more evidence. With little data it says so rather than pretending.
"""
from __future__ import annotations

import math

MIN_MARKS = 8


def fit(examples: list[tuple[list[float], int, float]], l2: float = 1.0, steps: int = 400) -> list[float] | None:
    """examples: (features, label 0/1, weight). Returns weights (bias last) or None if there is too little."""
    marks = [e for e in examples if e[2] >= 1.0]
    if len(marks) < MIN_MARKS or len({e[1] for e in marks}) < 2:
        return None
    n = len(examples[0][0])
    w = [0.0] * (n + 1)
    lr = 0.3
    tot = sum(e[2] for e in examples)
    for _ in range(steps):
        g = [0.0] * (n + 1)
        for x, y, wt in examples:
            z = sum(wi * xi for wi, xi in zip(w, x)) + w[-1]
            p = 1 / (1 + math.exp(-max(-30, min(30, z))))
            d = (p - y) * wt
            for i in range(n):
                g[i] += d * x[i]
            g[-1] += d
        for i in range(n):
            w[i] -= lr * (g[i] / tot + l2 * w[i] / tot)
        w[-1] -= lr * g[-1] / tot
    return w


def score(w: list[float] | None, x: list[float]) -> float | None:
    if not w:
        return None
    z = sum(wi * xi for wi, xi in zip(w, x)) + w[-1]
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def explain(w: list[float] | None, names: list[str]) -> list[str]:
    if not w:
        return []
    pairs = sorted(zip(names, w[:-1]), key=lambda p: -abs(p[1]))[:3]
    return [f"you {'like' if v > 0 else 'avoid'} {n}" for n, v in pairs if abs(v) > 0.15]
