"""COLLIDE Web: the same recommendation code, run in the browser through Pyodide.

Pure Python + numpy only: no files, threads, subprocesses or network. The page hands in a Rekordbox XML export and,
for tracks it may listen to, decoded mono audio. Nothing here leaves the user's computer.
"""
from __future__ import annotations

import random
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import numpy as np

from .explore import assist as xassist
from .explore import transitions as xtrans
from .intel import intent, pair, rhythm, styles

MINOR = {"G#m": "1A", "Abm": "1A", "D#m": "2A", "Ebm": "2A", "A#m": "3A", "Bbm": "3A", "Fm": "4A", "Cm": "5A", "Gm": "6A",
         "Dm": "7A", "Am": "8A", "Em": "9A", "Bm": "10A", "F#m": "11A", "Gbm": "11A", "C#m": "12A", "Dbm": "12A"}
MAJOR = {"B": "1B", "Cb": "1B", "F#": "2B", "Gb": "2B", "Db": "3B", "C#": "3B", "Ab": "4B", "G#": "4B", "Eb": "5B", "D#": "5B",
         "Bb": "6B", "A#": "6B", "F": "7B", "C": "8B", "G": "9B", "D": "10B", "A": "11B", "E": "12B"}


def camelot(tonality: str) -> str:
    k = (tonality or "").strip()
    if not k:
        return ""
    if k[:-1].isdigit() and k[-1] in "AB" and 1 <= int(k[:-1]) <= 12:
        return k
    if k[:-1].isdigit() and k[-1] in "md" and 1 <= int(k[:-1]) <= 12:  # Open Key: 1m = 6A ... shift by 5
        return f"{(int(k[:-1]) + 4) % 12 + 1}{'A' if k[-1] == 'm' else 'B'}"
    k = k.replace("min", "m").replace("maj", "").replace("♯", "#").replace("♭", "b").strip()
    return MINOR.get(k) or MAJOR.get(k) or ""


def parse_rekordbox_xml(text: str) -> dict:
    """Tracks (title, artist, bpm, key, beat grid, cues, file name) and playlists from File > Export Collection in xml format."""
    root = ET.fromstring(text)
    tracks, by_id = [], {}
    coll = root.find("COLLECTION")
    for el in (coll if coll is not None else []):
        if el.tag != "TRACK":
            continue
        loc = unquote(el.get("Location", "")).replace("file://localhost/", "").replace("file:///", "")
        bpm = float(el.get("AverageBpm") or 0) or None
        grid = [(float(t.get("Inizio", 0)), float(t.get("Bpm", 0)), int(t.get("Battito", 1) or 1)) for t in el.findall("TEMPO")]
        cues = sorted(float(c.get("Start", 0)) for c in el.findall("POSITION_MARK") if c.get("Type", "0") == "0")
        t = {"n": len(tracks), "id": el.get("TrackID", ""), "title": el.get("Name", "") or "?", "artist": el.get("Artist", ""),
             "genre": el.get("Genre", ""), "bpm": round(bpm, 2) if bpm else None, "key": camelot(el.get("Tonality", "")),
             "seconds": float(el.get("TotalTime") or 0), "file": loc.rsplit("/", 1)[-1], "path": loc,
             "grid": grid, "cues": cues, "rating": int(el.get("Rating") or 0), "plays": int(el.get("PlayCount") or 0)}
        by_id[t["id"]] = t["n"]
        tracks.append(t)
    playlists = []

    def walk(node, prefix):
        for ch in node.findall("NODE"):
            name = ch.get("Name", "")
            if ch.get("Type") == "1":
                ns = [by_id[k.get("Key")] for k in ch.findall("TRACK") if k.get("Key") in by_id]
                playlists.append({"name": (prefix + " / " if prefix else "") + name, "ns": ns})
            else:
                walk(ch, (prefix + " / " if prefix else "") + name if name != "ROOT" else prefix)

    pl = root.find("PLAYLISTS")
    if pl is not None:
        walk(pl, "")
    return {"tracks": tracks, "playlists": playlists}


def beats_from_grid(grid: list, seconds: float):
    """Rekordbox TEMPO markers -> beat times and bar positions (1-4), the same input the desktop app reads from the database."""
    if not grid or not seconds:
        return None, None
    beats, nos = [], []
    for i, (start, bpm, beat) in enumerate(grid):
        end = grid[i + 1][0] if i + 1 < len(grid) else seconds
        if bpm <= 0:
            continue
        step, t, b = 60.0 / bpm, start, beat
        while t < end - 1e-6:
            beats.append(t)
            nos.append(b)
            t += step
            b = b % 4 + 1
    return (np.asarray(beats), np.asarray(nos)) if len(beats) >= 16 else (None, None)


class Brain:
    """Holds one collection in memory. The page calls these methods through Pyodide."""

    def __init__(self, data: dict):
        self.tracks = data["tracks"]
        self.playlists = data["playlists"]
        self.rh: dict[int, dict] = {}
        self._ctx = None

    # -------------------------------------------------------------- listening
    def listen(self, n: int, pcm, sr: int) -> dict:
        """pcm: mono float32 samples at rhythm.SR, decoded by the browser. Runs the desktop app's rhythm analysis unchanged."""
        t = self.tracks[n]
        x = np.asarray(pcm, dtype=np.float32)
        if sr != rhythm.SR:
            raise ValueError(f"expected {rhythm.SR} Hz")
        old = rhythm._decode
        rhythm._decode = lambda _path: x
        try:
            beats, nos = beats_from_grid(t["grid"], len(x) / sr)
            r = rhythm.analyse("", beats, nos, bpm_hint=t["bpm"] or 0.0)
        finally:
            rhythm._decode = old
        if not r.get("error"):
            self.rh[n] = r
            self._ctx = None
        return {k: r[k] for k in ("energy", "density", "bass", "feel", "error") if k in r}

    def load_rhythms(self, saved: dict) -> int:
        """Readings kept in the browser's own storage from an earlier visit, keyed by track id."""
        ids = {t["id"]: t["n"] for t in self.tracks}
        for tid, r in saved.items():
            if tid in ids:
                self.rh[ids[tid]] = r
        self._ctx = None
        return len(self.rh)

    def rhythm_of(self, n: int):
        return self.rh.get(n)

    # -------------------------------------------------------------- ideas
    def _pd(self, t):
        return {"bpm": t["bpm"], "key": t["key"], "genres": [t["genre"]] if t["genre"] else [], "title": t["title"]}

    def ctx(self):
        """Library-wide scales, built the same way as the desktop app's (random pairs for sound closeness)."""
        if self._ctx is None:
            rs = list(self.rh.values())
            embs = [r["emb"] for r in rs if r.get("emb")]
            rnd = random.Random(7)
            sims = [styles.cosine(*rnd.sample(embs, 2)) for _ in range(min(3000, len(embs) * 10))] if len(embs) > 3 else []
            self._ctx = intent.Context(rs, sims)
        return self._ctx

    def next(self, n: int, intention: str = "flow", level: str = "copilot", limit: int = 12, only=None) -> dict:
        """Same path as the desktop lab's /api/x/next: the frozen intention ranking (rec-0.11), then the assist dial.
        No personal taste model yet in the web version, which in the desktop app also has no effect until you mark pairs."""
        a = self.tracks[n]
        ra = self.rh.get(n)
        ctx = self.ctx()
        pool = only if only is not None else range(len(self.tracks))
        scored = []
        for m in pool:
            b = self.tracks[m]
            if m == n or not b["bpm"]:
                continue
            rb = self.rh.get(m)
            p = pair.plan(self._pd(a), self._pd(b), ra, rb)
            it = intent.describe(p, ra, rb, styles.cosine((ra or {}).get("emb"), (rb or {}).get("emb")), ctx)
            k = it["keys"].get(intention, -1)
            if k > 0:
                scored.append((k, m, p, it, rb))
        scored.sort(key=lambda s: -s[0])
        cands = []
        for k, m, p, it, rb in scored[:30]:
            b = self.tracks[m]
            tx = xtrans.options(self._pd(a), self._pd(b), ra, rb, limit=2)
            best = (tx["options"] or [{}])[0]
            gap, _ = pair._tempo(a["bpm"] or 0, b["bpm"] or 0)
            cands.append({"n": m, "ease": p["ease"], "kind": p["kind"], "tags": p["tags"], "close": it.get("close"), "bpm_gap": gap,
                          "warnings": [(2 if best.get("serious") else 1, w) for w in best.get("warnings", [])],
                          "why": it.get("why", []), "links": it.get("links", []), "changes": {},
                          "section": best.get("say", ""), "how": best.get("how", []), "level": best.get("level", ""), "source": "rec-0.11"})
        st = xassist.settings(level, {})
        return {"options": xassist.apply(cands, st)[:limit], "intention": intention, "analysed": ra is not None,
                "listened": len(self.rh), "assist": level}

    def transition(self, na: int, nb: int) -> dict:
        a, b = self.tracks[na], self.tracks[nb]
        return xtrans.both_ways(self._pd(a), self._pd(b), self.rh.get(na), self.rh.get(nb))

    def surprise(self, n: int, k: int = 3, seed: int | None = None) -> list:
        """Never-played, unrated tracks a direct mix away, spread across keys and tempos."""
        rnd = random.Random(seed)
        a = self.tracks[n]
        pool = [t for t in self.tracks if t["n"] != n and t["bpm"] and not t["plays"] and not t["rating"]]
        ok = []
        for t in pool:
            p = pair.plan(self._pd(a), self._pd(t), self.rh.get(n), self.rh.get(t["n"]))
            if p["ease"] >= 40:
                ok.append(t["n"])
        rnd.shuffle(ok)
        return ok[:k]
