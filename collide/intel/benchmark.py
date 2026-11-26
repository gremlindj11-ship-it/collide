"""Benchmarks for the analysis. Two kinds:

1. Synthetic: generated drum patterns and chord loops with a known tempo and key. This proves the
   maths is right and shows where it breaks (octaves, relative keys). It is far easier than real
   music, so it is a floor, not a promise.
2. Against rekordbox: your own files, compared with the BPM and key rekordbox already holds for
   them. This is the benchmark that matters and needs your library.
"""
from __future__ import annotations

import numpy as np

from .analysis import CAM_MAJOR, CAM_MINOR, SR, estimate_key, estimate_tempo

PATTERNS = {
    # 16 steps per bar: (kick, snare, hat)
    "four-on-the-floor": ("x...x...x...x...", "....x.......x...", "..x...x...x...x."),
    "breakbeat": ("x.........x.....", "....x.......x...", "x.x.x.x.x.x.x.x."),
    "two-step": ("x.........x.....", "....x.......x...", "..x..x..x.x..x.."),
    "half-time": ("x...............", "........x.......", "x.x.x.x.x.x.x.x."),
}


def _drum(kind: str, n: int, rng) -> np.ndarray:
    t = np.arange(n) / SR
    if kind == "kick":
        return np.sin(2 * np.pi * (50 + 90 * np.exp(-t * 35)) * t) * np.exp(-t * 14)
    if kind == "snare":
        return (rng.standard_normal(n) * 0.6 + np.sin(2 * np.pi * 190 * t) * 0.4) * np.exp(-t * 22)
    return rng.standard_normal(n) * np.exp(-t * 90) * 0.35


def drum_loop(bpm: float, pattern: str, seconds: float = 40.0, swing: float = 0.0, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros(int(seconds * SR), dtype=np.float32)
    step = 60.0 / bpm / 4
    kick, snare, hat = PATTERNS[pattern]
    hits = {"kick": _drum("kick", int(0.4 * SR), rng), "snare": _drum("snare", int(0.25 * SR), rng), "hat": _drum("hat", int(0.08 * SR), rng)}
    i = 0
    while i * step < seconds:
        for name, row in (("kick", kick), ("snare", snare), ("hat", hat)):
            if row[i % 16] == "x":
                when = i * step + (swing * step if i % 2 else 0.0)
                a = int(when * SR)
                h = hits[name][: max(0, len(out) - a)]
                out[a : a + len(h)] += h * (0.9 + 0.2 * rng.random())
        i += 1
    out += rng.standard_normal(len(out)).astype(np.float32) * 0.01
    return out / (np.abs(out).max() + 1e-9) * 0.8


def chord_loop(tonic: int, major: bool, seconds: float = 30.0, detune_cents: float = 0.0, seed: int = 0) -> np.ndarray:
    """i-i-VI-VII (minor) or I-I-IV-V (major): the home chord gets half the time, as in most
    dance music, with a bass line and a simple melody."""
    rng = np.random.default_rng(seed)
    scale = [0, 2, 4, 5, 7, 9, 11] if major else [0, 2, 3, 5, 7, 8, 10]
    degrees = [0, 0, 3, 4] if major else [0, 0, 5, 6]
    base = 261.6256 * 2 ** ((tonic + detune_cents / 100) / 12)
    out = np.zeros(int(seconds * SR), dtype=np.float32)
    bar = 2.0
    t = np.arange(int(bar * SR)) / SR
    env = np.minimum(1, t * 30) * np.exp(-t * 0.8)
    b = 0
    while b * bar < seconds:
        d = degrees[b % 4]
        notes = [scale[(d + k) % 7] + 12 * ((d + k) // 7) for k in (0, 2, 4)]
        seg = np.zeros(len(t))
        for semis in notes:
            f = base * 2 ** (semis / 12)
            seg += sum(np.sin(2 * np.pi * f * h * t) / h for h in (1, 2, 3)) * 0.2
        seg += np.sin(2 * np.pi * base / 4 * 2 ** (notes[0] % 12 / 12) * t) * 0.5  # bass on the chord root
        mel = scale[int(rng.integers(0, 7))]
        seg += np.sin(2 * np.pi * base * 2 * 2 ** (mel / 12) * t) * 0.15
        a = int(b * bar * SR)
        s = (seg * env)[: max(0, len(out) - a)]
        out[a : a + len(s)] += s
        b += 1
    out += rng.standard_normal(len(out)).astype(np.float32) * 0.005
    return out / (np.abs(out).max() + 1e-9) * 0.8


def pad(seconds: float = 40.0, seed: int = 0) -> np.ndarray:
    """A beatless drone: the control case. A good tempo estimator should say it is unsure."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    x = sum(np.sin(2 * np.pi * f * t + rng.random() * 6) * (1 + 0.3 * np.sin(2 * np.pi * rng.random() * 0.2 * t)) for f in (110, 165, 220, 277))
    return (x / np.abs(x).max() * 0.6).astype(np.float32)


def fold(bpm: float) -> float:
    from .analysis import RANGE

    while bpm < RANGE[0]:
        bpm *= 2
    while bpm >= RANGE[1]:
        bpm /= 2
    return bpm


def _camelot(tonic: int, major: bool) -> str:
    return f"{CAM_MAJOR[tonic]}B" if major else f"{CAM_MINOR[tonic]}A"


def key_relation(truth: str, got: str) -> str:
    if truth == got:
        return "exact"
    nt, lt, ng, lg = int(truth[:-1]), truth[-1], int(got[:-1]), got[-1]
    step = (ng - nt) % 12
    if nt == ng:
        return "relative"
    if lt == lg and step in (1, 11):
        return "fifth"
    return "wrong"


def synthetic(use_librosa: bool = False) -> dict:
    tempo_rows, by_pattern = [], {}
    for pattern in PATTERNS:
        for i, bpm in enumerate([70, 82, 90, 96, 104, 112, 120, 124, 128, 133, 140, 150, 160, 168, 174, 180]):
            swing = 0.25 if pattern == "two-step" else 0.0
            x = drum_loop(bpm, pattern, swing=swing, seed=i)
            if i % 4 == 3:  # every fourth loop gets a wobbly tempo, like a vinyl rip or live drummer
                t = np.arange(len(x)) / SR
                x = np.interp(t + 0.012 * np.sin(2 * np.pi * t / 9.0), t, x).astype(np.float32)  # about +/-0.8%
            truth = fold(bpm)  # scored against the same fixed range COLLIDE reports in
            got, alt, conf = estimate_tempo(x)
            exact = abs(got / truth - 1) <= 0.01
            octave = exact or any(abs(got / (truth * r) - 1) <= 0.01 for r in (0.5, 2.0))
            alt_ok = exact or (bool(alt) and abs(alt / bpm - 1) <= 0.01) or abs(got / bpm - 1) <= 0.01
            row = {"pattern": pattern, "truth": truth, "got": got, "alt": alt, "conf": conf, "exact": exact, "octave": octave, "alt_ok": alt_ok}
            if use_librosa:
                import librosa

                lb = float(np.atleast_1d(librosa.beat.beat_track(y=x, sr=SR)[0])[0])
                row["librosa"] = lb
                row["librosa_exact"] = abs(lb / truth - 1) <= 0.01
                row["librosa_octave"] = row["librosa_exact"] or any(abs(lb / (truth * r) - 1) <= 0.01 for r in (0.5, 2.0))
            tempo_rows.append(row)
            by_pattern.setdefault(pattern, []).append(row)
    key_rows = []
    for profile in ("krumhansl", "temperley"):
        for drums in (False, True):
            for major in (True, False):
                for tonic in range(12):
                    for detune in (0.0, 25.0):
                        x = chord_loop(tonic, major, detune_cents=detune, seed=tonic)
                        if drums:  # the harder, more realistic case: a full drum pattern on top
                            x = 0.5 * x + 0.6 * drum_loop(100 + tonic * 6, list(PATTERNS)[tonic % 4], 30.0, seed=tonic)[: len(x)]
                        got, _, alt, conf = estimate_key(x, profile)
                        truth = _camelot(tonic, major)
                        key_rows.append({"profile": profile, "drums": drums, "truth": truth, "got": got, "alt": alt, "conf": conf, "rel": key_relation(truth, got)})
    controls = [estimate_tempo(pad(seed=i))[2] for i in range(6)]
    return {"tempo": tempo_rows, "key": key_rows, "beatless_conf": controls}


def summarise(result: dict) -> str:
    t, k = result["tempo"], result["key"]
    pct = lambda rows, f: f"{100 * sum(1 for r in rows if f(r)) / max(len(rows), 1):.0f}%"
    lines = ["| Tempo test (synthetic drums, 60-180 BPM) | Loops | Within 1%, in COLLIDE's 88-176 range | Right or an octave out | Original tempo is the estimate or its listed alternative |", "| --- | --- | --- | --- | --- |"]
    for p in PATTERNS:
        rows = [r for r in t if r["pattern"] == p]
        lines.append(f"| {p} | {len(rows)} | {pct(rows, lambda r: r['exact'])} | {pct(rows, lambda r: r['octave'])} | {pct(rows, lambda r: r['alt_ok'])} |")
    lines.append(f"| **all** | {len(t)} | {pct(t, lambda r: r['exact'])} | {pct(t, lambda r: r['octave'])} | {pct(t, lambda r: r['alt_ok'])} |")
    if t and "librosa" in t[0]:
        lines.append(f"| librosa beat tracker, same audio | {len(t)} | {pct(t, lambda r: r['librosa_exact'])} | {pct(t, lambda r: r['librosa_octave'])} | n/a |")
    right = [r["conf"] for r in t if r["exact"]]
    wrong = [r["conf"] for r in t if not r["exact"]]
    lines += ["", f"Tempo confidence: mean {np.mean(right) if right else 0:.2f} when exact" + (f", {np.mean(wrong):.2f} when not" if wrong else "")
              + f"; on beatless drones (should be low): mean {np.mean(result.get('beatless_conf', [0])):.2f}, highest {max(result.get('beatless_conf', [0])):.2f}.", "",
              "| Key test (synthetic chords, 24 keys, in tune and 25 cents sharp) | Loops | Exact | Relative major/minor | A fifth away | Unrelated |", "| --- | --- | --- | --- | --- | --- |"]
    for prof in ("krumhansl", "temperley"):
        for drums in (False, True):
            rows = [r for r in k if r["profile"] == prof and r["drums"] == drums]
            lines.append(f"| {prof} profile, {'with drums' if drums else 'chords only'} | {len(rows)} | " + " | ".join(pct(rows, lambda r, x=x: r["rel"] == x) for x in ("exact", "relative", "fifth", "wrong")) + " |")
    used = [r for r in k if r["profile"] == "krumhansl"]
    right = [r["conf"] for r in used if r["rel"] == "exact"]
    wrong = [r["conf"] for r in used if r["rel"] != "exact"]
    lines += ["", f"Key confidence (krumhansl): mean {np.mean(right) if right else 0:.2f} when exact, {np.mean(wrong) if wrong else 0:.2f} when not."]
    return "\n".join(lines)


def against_rekordbox(pairs: list[tuple[dict, dict]]) -> str:
    """pairs: (rekordbox values {"bpm","key"}, COLLIDE values {"bpm","bpm_alt","key"}) per track."""
    tb = [(r, c) for r, c in pairs if r.get("bpm") and c.get("bpm")]
    tk = [(r, c) for r, c in pairs if r.get("key") and c.get("key")]
    pct = lambda n, d: f"{100 * n / max(d, 1):.0f}%"
    exact = sum(1 for r, c in tb if abs(c["bpm"] / r["bpm"] - 1) <= 0.01)
    octave = sum(1 for r, c in tb if any(abs(c["bpm"] / (r["bpm"] * m) - 1) <= 0.01 for m in (0.5, 1, 2)))
    rel = [key_relation(r["key"], c["key"]) for r, c in tk]
    return (f"Tempo, {len(tb)} tracks: {pct(exact, len(tb))} within 1% of rekordbox, {pct(octave, len(tb))} right or an octave out.\n"
            f"Key, {len(tk)} tracks: {pct(rel.count('exact'), len(tk))} same as rekordbox, {pct(rel.count('relative'), len(tk))} relative major/minor, "
            f"{pct(rel.count('fifth'), len(tk))} a fifth away, {pct(rel.count('wrong'), len(tk))} unrelated.\n"
            "rekordbox is not ground truth either; where they disagree, check by ear.")
