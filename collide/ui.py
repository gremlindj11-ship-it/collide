"""Local web interface. Runs on your own machine only (127.0.0.1); nothing is uploaded anywhere."""
from __future__ import annotations

import hashlib
import json
import math
import mimetypes
import os
import re
import secrets
import subprocess
import threading
import time
import webbrowser
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, feed, testing, gig, lab, quality, rblink, safety, setorder, soulseek, taste, tricks
from .intel import intent, styles
from .explore import assist as xassist, bridges as xbridges, evidence as xevidence, surprise as xsurprise, transitions as xtrans
from .intel import pair as pairs
from .intel.worker import Worker
from .core import AUDIO_EXT, find_track, norm
from .intake import Intake, LABELS
from .library import analyse_library, assemble, config, playlist_files, save_config
from .output import safe_name
from .rekordbox import PROFILES
from .setorder import LEVELS, SOURCE_WORDS, Equipment, difficulty, explain, guide_steps, scores, suggest_order, track_confidence, transition

PAGE = Path(__file__).with_name("ui.html")
DESK = Path(__file__).with_name("desk.html")
TESTPAGE = Path(__file__).with_name("test.html")
MAX_UPLOAD = 2 * 1024**3


def _jitter(key: str, salt: str) -> float:
    return int(hashlib.md5((salt + key).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF * 2 - 1


class App:
    def __init__(self, extra_playlists: list[str], out: Path):
        self.out = out
        self.extra = list(extra_playlists)
        self.moves = lab.load_all()
        self.peaks: dict[str, list[float]] = {}
        self.job = {"running": False, "log": [], "finished": 0}
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(24)  # the page must present this on every change; other sites cannot read it
        self.kit = Equipment()
        try:
            self.kit = Equipment.from_dict(json.loads((out / "profile.json").read_text(encoding="utf-8")))
        except Exception:
            pass
        self.rated: list[dict] = []
        try:
            for line in (out / "ratings.jsonl").read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                self.rated.append(r)
                if r["value"]:
                    setorder.FEEDBACK[frozenset((r["a"], r["b"]))] = int(r["value"])
                else:
                    setorder.FEEDBACK.pop(frozenset((r["a"], r["b"])), None)
        except Exception:
            pass
        self.tricks = tricks.load(out)
        self.model = None
        self.worker = None
        self.reload()
        self.worker = Worker(out, lambda: bool(rblink.running()), self._grid_for)
        self.worker.allow_during_rekordbox = bool(config(out).get("analyse_with_rekordbox"))
        self._queue_analysis()
        self.watch_note = ""
        threading.Thread(target=self._watch_loop, daemon=True).start()

    def rb_sync(self) -> dict:
        """Look at Rekordbox's database; if it changed, take a proven copy. Cheap when nothing changed."""
        inst = rblink.install()
        self.rb_install = inst
        if not inst["found"]:
            return {}
        st = rblink.snapshot(inst["db_dir"], self.out / "rekordbox")
        if st.get("ok") and not st.get("stale") and inst.get("version") and st.get("verified_on") != inst["version"]:
            st["verified_on"] = inst["version"]  # this Rekordbox version has now been read successfully
            rblink._save(self.out / "rekordbox", st)
        return st

    # ------------------------------------------------------------------ listening (rhythm) and taste
    def _grid_for(self, path: str):
        """Rekordbox's beatgrid for this file, from its analysis file (read only), or None."""
        rid = self.rb_by_path.get(os.path.normcase(path))
        r = self.rb_rec.get(rid) if rid else None
        inst = getattr(self, "rb_install", {}) or {}
        if not r or not r.get("anlz") or not inst.get("db_dir"):
            return None
        f = Path(inst["db_dir"]) / "share" / r["anlz"].lstrip("/\\")
        if not f.is_file():
            return None
        from pyrekordbox import anlz

        tag = anlz.AnlzFile.parse_file(str(f)).get_tag("PQTZ")
        nums, _, times = tag.get()
        return times, nums

    def _queue_analysis(self) -> None:
        if not self.worker:
            return
        fav = lambda t: -(self._rb_fields(t).get("rating") or 0) * 10 - (self._rb_fields(t).get("plays") or 0)
        ts = sorted((t for t in self.tracks if t.file), key=fav)
        self.worker.queue([(t.file, t.bpm_eff or 0, not t.camelot) for t in ts])

    def _apply_audio(self) -> None:
        """Fill keys Rekordbox does not have from COLLIDE's own listen (marked as such, lower confidence)."""
        if not self.worker:
            return
        for t in self.tracks:
            if t.file and not t.camelot:
                r = self.rh(t)
                if r and r.get("key"):
                    t.camelot, t.key_source, t.key_conf = r["key"], "audio", r.get("key_conf", 0.0)

    def rh(self, t) -> dict | None:
        """Rhythm reading plus, when the style model has listened, its styles, 4/4-vs-broken family and sound embedding."""
        r = self.worker.get(t.file) if self.worker and t.file else None
        if not r or r.get("error"):
            return None
        st = self.worker.get_style(t.file)
        if st:
            r = dict(r, four=st["four"], styles=st["styles"], emb=st["emb"],
                     feel="4/4" if st["four"] >= 0.65 else "broken" if st["four"] <= 0.35 else "in between")
        return r

    def _ictx(self):
        """Library-wide scales for the intentions, rebuilt only when new analysis arrived."""
        w = self.worker
        stamp = w.changed if w else 0
        if getattr(self, "_ictx_stamp", None) != stamp:
            rs = [self.rh(t) for t in self.tracks if t.file]
            rs = [r for r in rs if r]
            import random

            embs = [r["emb"] for r in rs if r.get("emb")]
            rnd = random.Random(7)
            sims = [styles.cosine(*rnd.sample(embs, 2)) for _ in range(min(3000, len(embs) * 10))] if len(embs) > 3 else []
            self._ictx_val, self._ictx_stamp = intent.Context(rs, sims), stamp
        return self._ictx_val

    def _pd(self, t) -> dict:
        return {"bpm": t.bpm_eff, "key": t.camelot, "genres": t.genres, "title": t.title}

    def refit(self) -> None:
        """Rebuild the taste model from your marks (+ history as weak evidence)."""
        by_id = {t.id: t for t in self.tracks}
        ex = []
        for r in self.rated:
            a, b = by_id.get(r.get("a")), by_id.get(r.get("b"))
            if a and b and r.get("value"):
                ex.append((pairs.features(self._pd(a), self._pd(b), self.rh(a), self.rh(b)), 1 if r["value"] > 0 else 0, 1.0))
        rev = {}
        for tid, rid in self.rb_id.items():
            rev.setdefault(rid, tid)
        for (x, y), n in self.together.get("pairs", {}).items():
            a, b = by_id.get(rev.get(x, "")), by_id.get(rev.get(y, ""))
            if a and b:
                ex.append((pairs.features(self._pd(a), self._pd(b), self.rh(a), self.rh(b)), 1, 0.5))
        self.model = taste.fit(ex) if ex else None
        self.model_n = sum(1 for e in ex if e[2] >= 1.0)

    def compare(self, na: int, nb: int) -> dict:
        a, b = self.tracks[na], self.tracks[nb]
        ra, rb = self.rh(a), self.rh(b)
        p = pairs.plan(self._pd(a), self._pd(b), ra, rb)
        lean = lambda r: {k: r[k] for k in ("feel", "density", "four_floor", "syncopation", "swing", "bass", "energy", "sections", "mix_in", "mix_out", "drop", "peaks", "grid", "seconds")} if r else None
        fx = pairs.features(self._pd(a), self._pd(b), ra, rb)
        you = taste.score(self.model, fx)
        it = intent.describe(p, ra, rb, styles.cosine((ra or {}).get("emb"), (rb or {}).get("emb")), self._ictx())
        sty = lambda r: {"styles": r.get("styles"), "four": r.get("four")} if r else None
        return {"a": na, "b": nb, "plan": p, "intent": it, "sa": sty(ra), "sb": sty(rb), "ra": lean(ra), "rb": lean(rb), "scores": scores(a, b),
                "rating": setorder.FEEDBACK.get(frozenset((a.id, b.id)), 0), "you": None if you is None else round(you * 100),
                "together": self.together["pairs"].get((self.rb_id.get(a.id), self.rb_id.get(b.id)), 0) if a.id in self.rb_id and b.id in self.rb_id else 0}

    def analysis_state(self) -> dict:
        w = self.worker
        s = dict(w.state) if w else {"status": "off"}
        if w:
            s["styles"] = dict(w.sstate, have=sum(1 for t in self.tracks if t.file and w.get_style(t.file)), fetching=getattr(self, "_fetching", ""))
        s.update(analysed=sum(1 for t in self.tracks if t.file and self.rh(t)), playable=sum(1 for t in self.tracks if t.file),
                 allow_rb=bool(w and w.allow_during_rekordbox), marks=getattr(self, "model_n", 0), learning=bool(self.model),
                 taste=taste.explain(self.model, pairs.FEATURE_NAMES), need=taste.MIN_MARKS)
        return s

    # ------------------------------------------------------------------ structured listening tests
    def _idea(self, a, b, ra=None, rb=None) -> dict:
        ra = ra if ra is not None else self.rh(a)
        rb = rb if rb is not None else self.rh(b)
        p = pairs.plan(self._pd(a), self._pd(b), ra, rb)
        it = intent.describe(p, ra, rb, styles.cosine((ra or {}).get("emb"), (rb or {}).get("emb")), self._ictx())
        return {"n": self.index[b.id], "title": b.title, "artist": b.artist, "bpm": round(b.bpm_eff, 1) if b.bpm_eff else None,
                "key": b.camelot, "styles": [x for x, _ in (rb or {}).get("styles") or []][:3], "why": it["why"], "links": it["links"],
                "fits": it["fits"], "changes": it["changes"], "ease": p["ease"], "a_out": (ra or {}).get("mix_out"), "b_in": (rb or {}).get("mix_in")}

    def _seed(self, a) -> dict:
        return {"n": self.index[a.id], "title": a.title, "artist": a.artist, "bpm": round(a.bpm_eff, 1) if a.bpm_eff else None, "key": a.camelot}

    def test_tracks(self) -> dict:
        return {"tracks": [{"n": i, "title": t.title, "artist": t.artist, "bpm": round(t.bpm_eff, 1) if t.bpm_eff else None,
                            "key": t.camelot, "audio": bool(t.file), "listened": bool(t.file and self.rh(t))}
                           for i, t in enumerate(self.tracks) if t.file and t.bpm_eff]}

    def test_ideas(self, n: int, kind: str) -> dict:
        a = self.tracks[n]
        res = self.next_up(n, "blend", 3, sort=kind)
        ideas = [self._idea(a, self.tracks[o["n"]]) for o in res["options"]]
        note = "" if ideas else ("Nothing in your library fits this yet." if res.get("analysed") else "COLLIDE has not listened to this track yet.")
        return {"a": self._seed(a), "ideas": ideas, "note": note}

    def test_pairs(self, kind: str, limit: int = 6) -> dict:
        """Tempo: half/double/3:4 relations that still blend. Cross: tracks that sound different but blend."""
        import random

        pool = [t for t in self.tracks if t.file and t.bpm_eff and self.rh(t)]
        if len(pool) < 4:
            return {"pairs": [], "note": "Needs more listened tracks: let COLLIDE listen first (close Rekordbox for a while)."}
        rnd = random.Random()
        out, tries = [], 0
        while len(out) < limit and tries < 4000:
            tries += 1
            a, b = rnd.sample(pool, 2)
            ra, rb = self.rh(a), self.rh(b)
            p = pairs.plan(self._pd(a), self._pd(b), ra, rb)
            if kind == "tempo":
                ok = p["tempo_relation"] not in ("same tempo", "unknown") and p["ease"] >= 30
            else:
                sim = styles.cosine(ra.get("emb"), rb.get("emb"))
                ok = (sim is not None and sim < 0.45 or sim is None and pairs._feel_change(ra, rb)) and p["ease"] >= 40
            if ok and all(x["b"]["n"] != self.index[b.id] for x in out):
                out.append({"a": dict(self._seed(a)), "b": self._idea(a, b, ra, rb)})
        return {"pairs": out, "note": "" if out else "No such pairs found among the tracks listened to so far."}

    # ------------------------------------------------------------------ COLLIDE-lab: explore layer (never alters rec-0.11)
    def _xmodel(self):
        stamp = ((self.worker.changed if self.worker else 0), len(self.tracks))
        if getattr(self, "_xm_stamp", None) != stamp:
            rows, pos = [], {}
            for i, t in enumerate(self.tracks):
                if not (t.file and t.bpm_eff):
                    continue
                r = self.rh(t) or {}
                pos[i] = len(rows)
                rows.append({"n": i, "bpm": t.bpm_eff, "key": t.camelot, "emb": r.get("emb"), "energy": r.get("energy"), "four": r.get("four")})
            self._xm, self._xpos, self._xm_stamp = (xbridges.build(rows) if rows else None), pos, stamp
        return self._xm, self._xpos

    def x_map(self) -> dict:
        """2-D positions for the map. 'Sound' uses the style embeddings (PCA), only for tracks that have one."""
        import numpy as np
        M, pos = self._xmodel()
        pts = []
        if M is not None:
            rows = [t for t in M["tracks"] if t.get("emb") is not None]
            if len(rows) >= 5:
                X = np.asarray([r["emb"] for r in rows], dtype=float)
                X = X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)
                X = X - X.mean(0)
                _, _, vt = np.linalg.svd(X, full_matrices=False)
                Y = X @ vt[:2].T
                Y = Y / (np.abs(Y).max(0) + 1e-9)
                pts = [{"n": r["n"], "x": round(float(y[0]), 4), "y": round(float(y[1]), 4)} for r, y in zip(rows, Y)]
        return {"sound": pts, "need": 5}

    def _style1(self, n: int) -> str:
        st = (self.rh(self.tracks[n]) or {}).get("styles") or []
        return st[0][0] if st else ""

    def x_transition(self, na: int, nb: int) -> dict:
        a, b = self.tracks[na], self.tracks[nb]
        res = xtrans.both_ways(self._pd(a), self._pd(b), self.rh(a), self.rh(b))
        rid = lambda t: self.rb_rec.get(self.rb_id.get(t.id, "")) if hasattr(self, "rb_rec") else None
        res["evidence"] = xevidence.pair_summary(a.id, b.id, self.together.get("pairs", {}), setorder.FEEDBACK, rid(a), rid(b))
        res["source"] = "transitions-" + __import__("collide.explore", fromlist=["VERSION"]).VERSION
        return res

    def x_bridge(self, na: int, nb: int) -> dict:
        M, pos = self._xmodel()
        if M is None or na not in pos or nb not in pos:
            return {"error": "Both tracks need a tempo and an audio file."}
        r = xbridges.routes(M, pos[na], pos[nb])
        tr = lambda n: {"n": n, "title": self.tracks[n].title, "artist": self.tracks[n].artist, "bpm": round(self.tracks[n].bpm_eff, 1),
                        "key": self.tracks[n].camelot, "style": self._style1(n)}
        for route in r["routes"]:
            route["label"] = xbridges.describe(route, self._style1)
            route["tracks"] = [tr(n) for n in route["via"]]
        r.update(a=tr(na), b=tr(nb), source="bridge-0.1",
                 note="" if any((self.rh(self.tracks[n]) or {}).get("emb") for n in (na, nb)) else "Sound similarity is off until the style model has listened: routes use tempo, key and energy only.")
        return r

    def x_surprise(self, n: int, k: int = 3) -> dict:
        M, pos = self._xmodel()
        if M is None or n not in pos:
            return {"ideas": [], "note": "This track needs a tempo and an audio file."}
        hist = {x for h in (self.lib.rb or {}).get("histories", []) for x in h["tracks"]}
        listed = {x for p in (self.lib.rb or {}).get("playlists", []) for x in p["tracks"]}
        marked = {i for k2 in setorder.FEEDBACK for i in k2}
        neg, vis = [], []
        for row in M["tracks"]:
            t = self.tracks[row["n"]]
            rid = self.rb_id.get(t.id)
            rec = self.rb_rec.get(rid) if rid and hasattr(self, "rb_rec") else None
            plays = (rec or {}).get("plays") or 0
            neg.append(not plays and rid not in hist and rid not in listed and t.id not in marked)
            vis.append(float(plays) + (1.0 if rid in hist else 0.0))
        ideas = xsurprise.pick(M, pos[n], neg, vis, k)
        for it in ideas:
            m = M["tracks"][it["i"]]["n"]
            it.update(n=m, title=self.tracks[m].title, artist=self.tracks[m].artist, bpm=round(self.tracks[m].bpm_eff, 1),
                      key=self.tracks[m].camelot, style=self._style1(m))
            it.pop("i", None)
        return {"ideas": ideas, "source": "surprise-0.1", "note": "" if ideas else "Nothing neglected and reachable from here."}

    def x_settings(self, raw: dict | None = None) -> dict:
        cfg = config(self.out)
        cur = cfg.get("assist") or {"level": "copilot", "custom": {}}
        if raw is not None:
            cur = {"level": raw.get("level") if raw.get("level") in xassist.LEVELS else cur["level"],
                   "custom": {k: v for k, v in (raw.get("custom") or {}).items() if k in xassist.CHOICES or k == "steering"}}
            cfg["assist"] = cur
            save_config(self.out, cfg)
        return {"level": cur["level"], "custom": cur["custom"], "effective": xassist.settings(cur["level"], cur["custom"]),
                "levels": list(xassist.LEVELS), "choices": {k: list(v) for k, v in xassist.CHOICES.items()}}

    def x_next(self, n: int, intention: str, limit: int = 12) -> dict:
        """The frozen recommender's ideas for an intention (rec-0.11), passed through the assist policy."""
        st = self.x_settings()["effective"]
        res = self.next_up(n, "blend", 30, sort=intention)
        a = self.tracks[n]
        ra = self.rh(a)
        cands = []
        for o in res["options"]:
            b = self.tracks[o["n"]]
            rb = self.rh(b)
            tx = xtrans.options(self._pd(a), self._pd(b), ra, rb, limit=2)
            best = (tx["options"] or [{}])[0]
            ws = [(2 if best.get("serious") else 1, w) for w in best.get("warnings", [])]
            gap, _ = pairs._tempo(a.bpm_eff or 0, b.bpm_eff or 0)
            cands.append(dict(o, close=(o.get("intent") or {}).get("close"), bpm_gap=gap, warnings=ws,
                              why=(o.get("intent") or {}).get("why", []), links=(o.get("intent") or {}).get("links", []),
                              changes={}, section=best.get("say", ""), how=best.get("how", []), level=best.get("level", ""),
                              source="rec-0.11"))
        shown = xassist.apply(cands, st)[:limit]
        return {"options": shown, "assist": st, "intention": intention, "analysed": res.get("analysed"), "styled": res.get("styled")}

    # Blind comparison: COLLIDE's pick for an intention, mixed with simple baselines, sources hidden until the report.
    BLIND_SOURCES = {"collide": "COLLIDE (intention)", "keybpm": "Baseline: BPM + key only", "sound": "Baseline: sounds most alike",
                     "rbrule": "Baseline: Rekordbox-style rule (shared genre tag, BPM within 6%, compatible key)"}

    def test_blind(self, n: int, kind: str, per: int = 2) -> dict:
        import random

        from .setorder import key_penalty

        a = self.tracks[n]
        ra = self.rh(a)
        rnd = random.Random()
        pool = [t for t in self.tracks if t is not a and t.file and t.bpm_eff]
        gap = lambda t: min(abs(t.bpm_eff / a.bpm_eff - 1), abs(t.bpm_eff * 2 / a.bpm_eff - 1), abs(t.bpm_eff / 2 / a.bpm_eff - 1)) if a.bpm_eff else 1
        kp = lambda t: key_penalty(a.camelot or "", t.camelot or "")[0]
        picks: dict[int, set] = {}

        def add(src, ts):
            for t in ts[:per]:
                picks.setdefault(self.index[t.id], set()).add(src)

        add("collide", [self.tracks[o["n"]] for o in self.next_up(n, "blend", per, sort=kind)["options"]])
        top = sorted((t for t in pool if gap(t) <= 0.04), key=lambda t: (kp(t), gap(t)))[:10]
        rnd.shuffle(top)
        add("keybpm", top)
        if ra and ra.get("emb"):
            add("sound", sorted((t for t in pool if (self.rh(t) or {}).get("emb")), key=lambda t: -styles.cosine(ra["emb"], self.rh(t)["emb"])))
        ga = set(a.genres or [])
        rule = [t for t in pool if ga & set(t.genres or []) and gap(t) <= 0.06 and kp(t) <= 0.3]
        rnd.shuffle(rule)
        add("rbrule", rule)
        self._blind = getattr(self, "_blind", {})
        items = []
        for bn, srcs in picks.items():
            self._blind[(n, bn, kind)] = sorted(srcs)
            items.append(self._idea(a, self.tracks[bn], ra))
        rnd.shuffle(items)
        for it in items:  # nothing that gives the source away
            it.pop("fits", None)
            it["why"], it["links"], it["changes"] = [], [], {}
        return {"a": self._seed(a), "ideas": items, "kind": kind,
                "note": "" if items else "Nothing to compare yet: COLLIDE needs tempo for this track."}

    def test_save(self, raw: dict) -> dict:
        try:
            a, b = self.tracks[int(raw["a"])], self.tracks[int(raw["b"])]
        except (KeyError, ValueError, IndexError):
            return {"error": "Unknown tracks."}
        ra, rb = self.rh(a), self.rh(b)
        p = pairs.plan(self._pd(a), self._pd(b), ra, rb)
        it = intent.describe(p, ra, rb, styles.cosine((ra or {}).get("emb"), (rb or {}).get("emb")), self._ictx())
        rec = testing.clean(raw)
        if raw.get("blind"):
            intent_kind = raw.get("intent") if raw.get("intent") in intent.INTENTS else "flow"
            rec["kind"], rec["intent"] = "blind", intent_kind
            rec["sources"] = getattr(self, "_blind", {}).get((int(raw["a"]), int(raw["b"]), intent_kind), ["unknown"])
        rec.update(a=testing.snapshot(a, ra), b=testing.snapshot(b, rb),
                   rec={"why": it["why"], "links": it["links"], "fits": it["fits"], "kind": p["kind"], "ease": p["ease"],
                        "creative": p["creative"], "tempo": p["tempo_relation"], "plan": p["plan"]})
        testing.save(self.out / "tests.jsonl", rec)
        if "good" in rec["marks"] or "bad" in rec["marks"]:
            self.rate(int(raw["a"]), int(raw["b"]), 1 if "good" in rec["marks"] else -1)
        return {"ok": True, "count": len(testing.load(self.out / "tests.jsonl"))}

    def test_seeds(self) -> dict:
        """A fixed, shuffled seed plan so every source and intention is judged on the SAME seed tracks.
        Intention order rotates per seed (counterbalancing), so no intention is always judged first or tired."""
        import random

        pool = sorted((i for i, t in enumerate(self.tracks) if t.file and t.bpm_eff and self.rh(t)), key=lambda i: self.tracks[i].id)
        cfg = config(self.out)
        seed = cfg.get("test_seed")
        if seed is None:
            seed = random.randrange(1 << 30)
            cfg["test_seed"] = seed
            save_config(self.out, cfg)
        rnd = random.Random(seed)
        rnd.shuffle(pool)
        order = list(intent.INTENTS)
        plan = [{"n": n, "title": self.tracks[n].title, "artist": self.tracks[n].artist, "intentions": order[i % 4:] + order[:i % 4]}
                for i, n in enumerate(pool[:40])]
        return {"plan": plan, "note": "" if plan else "No listened tracks yet: let COLLIDE listen first."}

    def test_session(self, raw: dict) -> dict:
        rec = {k: max(0, min(10, int(raw[k]))) for k in ("exploration", "expressiveness", "enjoyment", "worth")
               if str(raw.get(k, "")).lstrip("-").isdigit()}
        rec["note"] = str(raw.get("note", ""))[:500]
        rec["instrument"] = "adapted-csi-4 (not the validated CSI)"
        testing.save(self.out / "sessions.jsonl", rec)
        return {"ok": True}

    def test_report(self) -> dict:
        tests = testing.load(self.out / "tests.jsonl")
        a = self.analysis_state()
        ctx = {"version": __version__, "library": f"{len(self.tracks)} tracks, {a.get('playable', 0)} with audio",
               "listened (rhythm)": a.get("analysed", 0), "style model": "on" if (a.get("styles") or {}).get("model") else "off",
               "sound-alike readings": (a.get("styles") or {}).get("have", 0), "taste marks": a.get("marks", 0),
               "Rekordbox": (getattr(self, "rb_install", {}) or {}).get("version", "?")}
        ctx["_repeats"] = testing.repeats(testing.load_all(self.out / "tests.jsonl"))
        ctx["_sessions"] = testing.load_all(self.out / "sessions.jsonl")
        md = testing.report(tests, ctx)
        name = "collide-test-report-" + time.strftime("%Y%m%d-%H%M") + ".md"
        d = self.out / "reports"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(md, encoding="utf-8")
        return {"md": md, "name": name, "file": str(d / name), "count": len(tests)}

    def styles_get(self) -> dict:
        """Fetch the style model once, on your click (18 MB, MTG Essentia models, CC BY-NC-SA 4.0), SHA-256 checked."""
        if not self.worker:
            return {"error": "Listening is off."}
        if self.worker.sstate.get("model"):
            return {"ok": True, "already": True}
        if getattr(self, "_fetching", ""):
            return {"ok": True, "busy": True}

        def go():
            self._fetching = "downloading"
            try:
                ok = styles.ensure_model(self.worker.model_dir)
                self._fetching = "" if ok else "failed: no copy matched the expected checksum, or no connection"
                if ok:
                    self.worker.model_ready()
            except Exception as e:
                self._fetching = f"failed: {type(e).__name__}"

        threading.Thread(target=go, daemon=True).start()
        return {"ok": True, "started": True}

    def analysis_set(self, raw: dict) -> dict:
        if "pause" in raw:
            self.worker.paused = bool(raw["pause"])
        if "allow_rb" in raw:
            self.worker.allow_during_rekordbox = bool(raw["allow_rb"])
            cfg = config(self.out)
            cfg["analyse_with_rekordbox"] = bool(raw["allow_rb"])
            save_config(self.out, cfg)
        return self.analysis_state()

    def rb_state(self) -> dict:
        inst, st, data = getattr(self, "rb_install", {}), rblink.read_status(self.out / "rekordbox"), self.lib.rb
        out = {"found": bool(inst.get("found")), "version": inst.get("version", ""), "running": rblink.running(), "reader": st.get("counts") is not None,
               "ok": bool(st.get("ok")), "error": st.get("error", ""), "taken": st.get("taken", 0), "db_modified": st.get("db_modified", 0),
               "link": str(rblink.link_folder(self.out)), "sent": self._sent(), "verified_on": st.get("verified_on", "")}
        if inst.get("version") and st.get("verified_on") and st["verified_on"] != inst["version"] and not st.get("ok"):
            out["error"] = f"Rekordbox {inst['version']} could not be read yet ({st.get('error', '')}). COLLIDE is using the last good copy from {st.get('verified_on')}; nothing was written to Rekordbox."
        if data:
            h = rblink.health(data)
            pt = self.together
            out.update(music=h["music"], missing=h["missing"][:50], folders=h["folders"][:6], with_cues=h["with_cues"], rated=h["rated"],
                       playlists=sum(1 for p in data["playlists"] if not p["folder"]), sessions=pt["sessions"], transitions=pt["transitions"], repeated=pt["repeated"])
        return out

    def _sent(self) -> dict:
        try:
            return json.loads((self.out / "rekordbox" / "sent.json").read_text(encoding="utf-8"))
        except Exception:
            return {}

    def rb_send(self, playlist, arc: str) -> dict:
        """Write playlists as .m3u8 into the one stable link folder. Only playlists whose contents changed since the
        last send are rewritten. Paths are the ones the tracks already live at; nothing is copied."""
        folder, sent, results = rblink.link_folder(self.out), self._sent(), []
        todo = range(len(self.playlists)) if playlist == "all" else [int(playlist)]
        known = {t["path"].lower().replace("\\", "/") for t in (self.lib.rb or {}).get("tracks", [])}
        for i in todo:
            name, ordered = self.ordered(i, arc)
            paths = [t.file for t in ordered if t.file and os.path.isfile(t.file)]
            digest = hashlib.sha256("\n".join(paths).encode("utf-8")).hexdigest()
            entry = {"playlist": name, "tracks": len(paths), "no_file": len(ordered) - len(paths),
                     "new_to_rekordbox": sum(1 for p in paths if p.lower().replace("\\", "/") not in known) if known else None}
            if not paths:
                results.append(dict(entry, state="nothing to send: no track on it has a file yet"))
                continue
            if sent.get(name, {}).get("sha") == digest and (folder / sent[name]["file"]).is_file():
                results.append(dict(entry, state="unchanged since last send", file=str(folder / sent[name]["file"])))
                continue
            dest = rblink.write_m3u8(folder, f"COLLIDE - {name}", paths)
            sent[name] = {"sha": digest, "file": dest.name, "at": int(time.time()), "tracks": len(paths)}
            results.append(dict(entry, state="written", file=str(dest)))
        (self.out / "rekordbox").mkdir(parents=True, exist_ok=True)
        (self.out / "rekordbox" / "sent.json").write_text(json.dumps(sent, indent=1), encoding="utf-8")
        return {"folder": str(folder), "results": results, "rb": self.rb_state()}

    def reload(self) -> None:
        try:
            self.rb_sync()
        except Exception:
            pass  # the link is a convenience; COLLIDE must open without it
        lib = assemble(self.out, self.extra)
        it = Intake(self.out, self.extra, copy=False, say=lambda *_: None)
        try:
            progress, review = it.progress(), it.review_items()
            extra = {"missing": it.missing_rows(), "sources": it.sources(), "overlap": it.overlap(), "plan": it.buy_plan(),
                     "blocked": [{"name": Path(p).name, "why": why} for p, why in safety.blocked_in(it.incoming)]}
        finally:
            it.close()
        with self.lock:
            self._new_cache = None
            self.progress, self.review, self.extra_state = progress, review, extra
            self.lib = lib
            self.together = rblink.played_together(lib.rb["histories"]) if lib.rb else {"sessions": 0, "transitions": 0, "repeated": 0, "pairs": {}}
            self.rb_id = {t.id: t.id[5:] for t in lib.tracks if t.id.startswith("rbdb:")}
            self.rb_rec = {r["id"]: r for r in (lib.rb or {}).get("tracks", [])}
            self.rb_by_path = {os.path.normcase(r["path"].replace("/", os.sep)): r["id"] for r in self.rb_rec.values() if r.get("path")}
            by_path = {r["path"].lower(): r["id"] for r in (lib.rb or {}).get("tracks", [])}
            for t in lib.tracks:
                if t.file and t.id not in self.rb_id and t.file.lower().replace("\\", "/") in by_path:
                    self.rb_id[t.id] = by_path[t.file.lower().replace("\\", "/")]
            self.tracks = lib.tracks
            self.playlists = lib.playlists
            self.index = {t.id: n for n, t in enumerate(lib.tracks)}
            self.sound = feed.sound_map(lib)
            self.feed_items = feed.build(lib)
        try:
            self.refit()
        except Exception:
            self.model = None
        self._queue_analysis()

    # ------------------------------------------------------------------ data for the page

    def position(self, t) -> tuple[float, float]:
        if t.camelot:
            slot = int(t.camelot[:-1]) - 1 + (0.5 if t.camelot.endswith("B") else 0)
            angle = slot / 12 * 2 * math.pi - math.pi / 2 + _jitter(t.id, "a") * 0.10
        else:
            angle = _jitter(t.id, "k") * math.pi
        bpm = t.bpm_eff or 120
        radius = 0.14 + 0.86 * min(max((bpm - 60) / 125, 0), 1) + _jitter(t.id, "r") * 0.012
        return round(math.cos(angle) * radius, 4), round(math.sin(angle) * radius, 4)

    def track_json(self, n: int) -> dict:
        t = self.tracks[n]
        status, fix = self.lib.status.get(t.id, ("", ""))
        x, y = self.position(t)
        sx, sy = self.sound.get(t.id, (None, None))
        tc, kc = track_confidence(t)
        return {
            "n": n, "artist": t.artist, "title": t.title, "version": t.version, "bpm": round(t.bpm_eff) if t.bpm_eff else None,
            "key": t.camelot, "energy": round(t.energy * 10, 1), "genres": t.genres[:3], "label": t.label, "year": t.released[:4],
            "seconds": round(t.duration), "playlists": self.lib.membership.get(t.id, []), "status": status, "fix": fix,
            "audio": bool(t.file), "x": x, "y": y, "sx": sx, "sy": sy,
            "tempo_from": SOURCE_WORDS[t.bpm_source] if t.bpm_eff else "", "key_from": SOURCE_WORDS[t.key_source] if t.camelot else "",
            "tempo_trust": round(tc * 100), "key_trust": round(kc * 100), "heard": bool(t.feat),
            "bpm_alt": round(t.bpm_alt) if t.bpm_alt and t.bpm_source == "audio" else None,
            **self._rb_fields(t),
        }

    def _rb_fields(self, t) -> dict:
        r = self.rb_rec.get(self.rb_id.get(t.id, ""), None) if hasattr(self, "rb_rec") else None
        f = {"file": os.path.basename(t.file) if t.file else "", "loose": t.id.startswith("file:")}
        h = self.rh(t) if getattr(self, "worker", None) else None
        if h:
            f.update(feel=h["feel"], density=round(h["density"] * 100), swing=pairs._swing(h), styles=", ".join(x for x, _ in (h.get("styles") or [])[:2]), bass=round(h["bass"] * 100), drop=h["drop"], mix_in=h["mix_in"])
        if r:
            f.update(in_rb=True, rating=r["rating"], cues=r["cues"], plays=r["plays"], added=r["added"])
        return f

    def sources(self) -> list[dict]:
        """Everything the left panel lists, as track index lists."""
        rev = {}
        for tid, rid in self.rb_id.items():
            rev.setdefault(rid, tid)
        n_of = lambda rid: self.index.get(rev.get(rid, ""), None)
        out = [{"kind": "lib", "name": "All tracks", "ns": list(range(len(self.tracks)))},
               {"kind": "lib", "name": "Playable here", "ns": [n for n, t in enumerate(self.tracks) if t.file]}]
        if self.lib.rb:
            out.append({"kind": "rb", "name": "Rekordbox collection", "ns": [n for n, t in enumerate(self.tracks) if t.id in self.rb_id]})
            for p in self.lib.rb["playlists"]:
                if not p["folder"] and p["tracks"]:
                    out.append({"kind": "rbpl", "name": p["name"], "ns": [x for x in (n_of(r) for r in p["tracks"]) if x is not None]})
            for h in reversed(self.lib.rb["histories"][-12:]):
                out.append({"kind": "hist", "name": h["name"], "ns": [x for x in (n_of(r) for r in h["tracks"]) if x is not None]})
            new, dup = self.new_music()
            out.append({"kind": "new", "name": "New: not in Rekordbox", "ns": new, "note": f"{len(dup)} more are copies of tracks Rekordbox already has (hidden)"})
            out.append({"kind": "lib", "name": "Overlooked", "ns": self.overlooked()})
        for name, tracks in self.playlists:
            seen = []
            for t in tracks:
                if self.index[t.id] not in seen:
                    seen.append(self.index[t.id])
            out.append({"kind": "spotify", "name": name, "ns": seen, "missing": sum(1 for n in seen if not self.tracks[n].file)})
        out.append({"kind": "lib", "name": "No file yet", "ns": [n for n, t in enumerate(self.tracks) if not t.file]})
        return out

    def _buy(self, t) -> dict | None:
        from urllib.parse import quote_plus

        s = quote_plus(f"{t.artists[0] if t.artists else ''} {t.title}".strip())
        return {"links": {"Bandcamp": f"https://bandcamp.com/search?q={s}&item_type=t", "Beatport": f"https://www.beatport.com/search?q={s}",
                          "SoundCloud": f"https://soundcloud.com/search/sounds?q={s}", "Juno": f"https://www.junodownload.com/search/?q%5Ball%5D%5B%5D={s}"}} if s else None

    def new_music(self) -> tuple[list[int], dict[int, str]]:
        """Files sitting in Rekordbox's folders (or COLLIDE's) that Rekordbox does not have, minus copies of ones it does.
        Copies: identical bytes (SHA-256, only checked when sizes match), or same title and length within 3 s."""
        import hashlib

        if getattr(self, "_new_cache", None) is not None:
            return self._new_cache
        def sha(p):
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for blk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(blk)
            return h.hexdigest()
        rb_files = [r["path"].replace("/", os.sep) for r in self.rb_rec.values() if r.get("exists")]
        by_size: dict[int, list[str]] = {}
        for p in rb_files:
            try:
                by_size.setdefault(os.path.getsize(p), []).append(p)
            except OSError:
                pass
        rb_titles = {}
        for tid, rid in self.rb_id.items():
            t = self.tracks[self.index[tid]] if tid in self.index else None
            if t:
                rb_titles.setdefault(norm(t.title), []).append(t)
        new, dup = [], {}
        for n, t in enumerate(self.tracks):
            if not t.file or t.id in self.rb_id:
                continue
            why = ""
            try:
                same = by_size.get(os.path.getsize(t.file), [])
                if same:
                    h = sha(t.file)
                    hit = next((p for p in same if sha(p) == h), None)
                    if hit:
                        why = "identical file: " + os.path.basename(hit)
            except OSError:
                pass
            if not why:
                twin = next((o for o in rb_titles.get(norm(t.title), []) if t.duration and o.duration and abs(o.duration - t.duration) < 3), None)
                if twin:
                    why = f"same title and length as {twin.artist} - {twin.title} in Rekordbox"
            if why:
                dup[n] = why
            else:
                new.append(n)
        self._new_cache = (new, dup)
        return self._new_cache

    def overlooked(self) -> list[int]:
        """In Rekordbox, never played and on no playlist, ranked by how many of your favourites they mix easily with."""
        hist = {x for h in (self.lib.rb or {}).get("histories", []) for x in h["tracks"]}
        listed = {x for p in (self.lib.rb or {}).get("playlists", []) for x in p["tracks"]}
        favs, cands = [], []
        for n, t in enumerate(self.tracks):
            rid = self.rb_id.get(t.id)
            r = self.rb_rec.get(rid) if rid else None
            if not r or not t.file or not t.bpm_eff:
                continue
            if (r["rating"] or 0) >= 4 or r["plays"] >= 3 or rid in hist:
                favs.append(t)
            elif not r["plays"] and rid not in listed:
                cands.append((n, t))
        # A forgotten track counts when it mixes easily with a favourite; when the style model has listened, it
        # also has to sound related (closeness from the embedding), so "fits" means more than tempo and key.
        fr = [(f, self.rh(f)) for f in favs]
        scored = []
        for n, t in cands:
            rt = self.rh(t)
            score = 0.0
            for f, rf in fr:
                if pairs.plan(self._pd(f), self._pd(t), rf, rt)["ease"] < 60:
                    continue
                sim = styles.cosine((rf or {}).get("emb"), (rt or {}).get("emb"))
                score += 1.0 if sim is None else max(0.0, (sim - 0.45) / 0.35)
            if score > 0:
                scored.append((score, n))
        return [n for _, n in sorted(scored, reverse=True)]

    def soulseek_add(self, ns: list[int], missing: bool = False) -> dict:
        """Put tracks on the Soulseek wishlist (a CSV in the data folder that the BatchSeek plugin reads).
        COLLIDE itself never searches or downloads."""
        items = soulseek.track_items([self.tracks[n] for n in ns if 0 <= n < len(self.tracks)], "idea")
        if missing and self.lib.rb:
            items += soulseek.missing_items(self.lib.rb.get("tracks", []))
        return soulseek.add(self.out, items)

    def crate_send(self, name: str, ns: list[int]) -> dict:
        name = (name or "COLLIDE crate").strip()[:80]
        paths = [self.tracks[n].file for n in ns if 0 <= n < len(self.tracks) and self.tracks[n].file and os.path.isfile(self.tracks[n].file)]
        if not paths:
            return {"error": "None of these tracks has an audio file on this computer."}
        known = {r["path"].lower() for r in self.rb_rec.values()}
        dest = rblink.write_m3u8(rblink.link_folder(self.out), f"COLLIDE - {name}", paths)
        return {"file": str(dest), "tracks": len(paths), "skipped": len(ns) - len(paths),
                "new_to_rekordbox": sum(1 for p in paths if p.lower().replace("\\", "/") not in known)}

    def crate_order(self, ns: list[int], arc: str) -> dict:
        ts = [self.tracks[n] for n in ns if 0 <= n < len(self.tracks)]
        ok = [t for t in ts if t.bpm_eff]
        rest = [t for t in ts if not t.bpm_eff]
        ordered = suggest_order(ok, arc if arc in ("peak", "rise", "keep") else "peak") + rest
        return {"ns": [self.index[t.id] for t in ordered], "unordered": len(rest)}

    def state(self) -> dict:
        self._apply_audio()
        cfg = config(self.out)
        return {
            "version": __version__,
            "playlists": [{"name": name, "count": len(tracks)} for name, tracks in self.playlists],
            "tracks": [self.track_json(n) for n in range(len(self.tracks))],
            "progress": self.progress, "review": self.review, "folders": {k: cfg[k] for k in ("incoming", "library", "review")},
            "linked": sum(1 for t in self.tracks if t.file), "heard": self.lib.analysed,
            "moves": [{"name": m.name, "title": m.title, "description": m.description, "params": m.params, "stage": m.stage} for m in self.moves.values()],
            "planned": [{"title": t, "description": d} for t, d in lab.PLANNED],
            "broken": lab.BROKEN, "kit": self.kit.to_dict(), "ratings": len([r for r in self.rated if r.get("value")]),
            "export_profiles": {k: v["label"] for k, v in PROFILES.items()},
            "out": str(self.out), "music": cfg.get("music", []), "has_xml": self.lib.xml is not None,
            "spotify_lists": len(playlist_files(self.out, self.extra)), "ffmpeg": bool(quality.ffmpeg()),
            "rb": self.rb_state(), "sources": self.sources(), "analysis": self.analysis_state(),
            "recorded_sets": [os.path.basename(p) for p in self.lib.recorded_sets],
            "buy": {self.index[t.id]: m["links"] for t in self.tracks if not t.file for m in [self._buy(t)] if m}, "watch": self.watching(), "watch_note": self.watch_note, "blocked": self.extra_state["blocked"],
            "missing_count": len(self.extra_state["missing"]), "overlap": self.extra_state["overlap"]["pairs"],
            "unsourced": sum(1 for s in self.extra_state["sources"] if s["source"] == "unknown"), "source_kinds": safety.SOURCES,
            "defender": (safety.defender_status()[1] if safety.IS_WINDOWS else "Not on Windows: the Microsoft Defender step is skipped here."),
            "mixes": sorted(p.name for p in (self.out / "Mixes").glob("*")) if (self.out / "Mixes").is_dir() else [],
        }

    def pair(self, a, b, steps: bool = False) -> dict:
        cost, tech = transition(a, b)
        out = {"n": self.index[b.id], "difficulty": difficulty(a, b), "tech": tech, "plain": explain(a, b, self.kit),
               "scores": scores(a, b), "rating": setorder.FEEDBACK.get(frozenset((a.id, b.id)), 0), "_cost": cost}
        ra, rb_ = self.rb_id.get(a.id), self.rb_id.get(b.id)
        if ra and rb_:  # a reminder of what you have actually done; never used to rank
            out["together"] = self.together["pairs"].get((ra, rb_), 0) + self.together["pairs"].get((rb_, ra), 0)
        if steps:
            out["steps"] = guide_steps(a, b, self.kit)
        return out

    def next_up(self, n: int, level: str, limit: int = 12, sort: str = "auto") -> dict:
        intent_mode = sort in intent.INTENTS
        res = self._next_up(n, "chaos" if intent_mode else level, 400 if intent_mode else 60)
        if intent_mode:  # an intention looks across the whole library, not one difficulty level
            seen = {o["n"] for o in res["options"]}
            res["options"] += [self.pair(self.tracks[n], b) for b in self.tracks if b is not self.tracks[n] and b.bpm_eff and self.index[b.id] not in seen][:400]
        a = self.tracks[n]
        ra = self.rh(a)
        ctx = self._ictx()
        for o in res["options"] + res["stretch"]:
            b = self.tracks[o["n"]]
            rb = self.rh(b)
            p = pairs.plan(self._pd(a), self._pd(b), ra, rb)
            o.update(ease=p["ease"], creative=p["creative"], kind=p["kind"], tags=p["tags"], rhythm=p["rhythm"])
            it = intent.describe(p, ra, rb, styles.cosine((ra or {}).get("emb"), (rb or {}).get("emb")), ctx)
            o["intent"] = {k: it[k] for k in ("fits", "why", "links", "close", "lift")}
            o["_ik"] = it["keys"]
            o["styles"] = [s for s, _ in (rb or {}).get("styles") or []][:3]
            y = taste.score(self.model, pairs.features(self._pd(a), self._pd(b), ra, rb))
            o["you"] = None if y is None else round(y * 100)
        if intent_mode:
            w = min(0.3, getattr(self, "model_n", 0) / 60)
            opts = [o for o in res["options"] if o["_ik"][sort] > 0 and self.tracks[o["n"]].file]
            opts.sort(key=lambda o: -(o["_ik"][sort] + w * (((o["you"] if o["you"] is not None else 50) / 100) - 0.5)))
            for o in res["options"] + res["stretch"]:
                o.pop("_ik", None)
            res.update(options=opts[:limit], mode=sort, analysed=bool(ra), styled=bool(ra and ra.get("emb")))
            return res
        for o in res["options"] + res["stretch"]:
            o.pop("_ik", None)
        mode = sort if sort in ("easy", "creative", "you") else ("creative" if level in ("collision", "chaos") else "easy")
        w = min(0.5, getattr(self, "model_n", 0) / 40)  # your taste counts for more as you mark more
        keyf = {"easy": lambda o: -(o["ease"] + w * 100 * ((o["you"] or 50) / 100 - 0.5)),
                "creative": lambda o: -(o["creative"] + 0.3 * o["ease"] + w * 100 * ((o["you"] or 50) / 100 - 0.5)),
                "you": lambda o: -((o["you"] if o["you"] is not None else 50) + 0.2 * o["ease"])}[mode]
        res["options"] = sorted(res["options"], key=keyf)[:limit]
        res["mode"] = mode
        res["analysed"] = bool(ra)
        return res

    def _next_up(self, n: int, level: str, limit: int = 12) -> dict:
        a = self.tracks[n]
        allowed = LEVELS.get(level, LEVELS["blend"])
        everything = [(difficulty(a, b), b) for b in self.tracks if b is not a and b.bpm_eff]
        options = [self.pair(a, b) for d, b in everything if d in allowed]
        if level == "chaos":
            options = [o for o in options if o["scores"]["compatibility"] >= 45]
            options.sort(key=lambda o: -o["scores"]["novelty"])
        else:
            options.sort(key=lambda o: o["_cost"])
        stretch = []
        if level == "flow":  # beginners still get to see ambitious ideas, with the steps spelled out
            harder = sorted((self.pair(a, b, steps=True) for d, b in everything if d != "easy"), key=lambda o: (o["difficulty"] != "medium", o["_cost"]))  # one step up first, cuts only if nothing else
            stretch = harder[:2]
        return {"options": options[:limit], "stretch": stretch}

    def ordered(self, playlist: int, arc: str) -> tuple[str, list]:
        name, tracks = self.playlists[playlist]
        seen, uniq = set(), []
        for t in tracks:
            if t.id not in seen and t.bpm_eff:
                seen.add(t.id)
                uniq.append(t)
        return name, suggest_order(uniq, arc if arc in ("peak", "rise", "keep") else "peak")

    def order(self, playlist: int, arc: str) -> dict:
        name, ordered = self.ordered(playlist, arc)
        rows = [{"n": self.index[ordered[0].id]}] if ordered else []
        rows += [self.pair(a, b) for a, b in zip(ordered, ordered[1:])]
        return {"playlist": name, "rows": rows}

    def run_move(self, name: str, raw: dict) -> dict:
        move = self.moves.get(name)
        if not move:
            return {"error": "Unknown move."}
        params = {}
        for p in move.params:
            value = raw.get(p["name"], p.get("default"))
            if p["type"] == "track":
                if not value:
                    if p.get("optional"):
                        continue
                    return {"error": f"Choose a track for '{p['label']}'."}
                track = find_track(self.tracks, str(value))
                if not track:
                    return {"error": f"Could not find a track matching '{value}'."}
                value = track
            elif p["type"] == "int":
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    value = p.get("default", 0)
            params[p["name"]] = value
        result = lab.run(name, [t for t in self.tracks if t.bpm_eff], params, str(raw.get("_level", "blend")), self.kit)
        for row in result.get("rows", []):
            row["_n"] = self.index.get(row.pop("_id", None))
            row.pop("_prev", None)
            if "_id2" in row:
                row["_n2"] = self.index.get(row.pop("_id2"))
            if "_pair" in row:
                row["_pair"] = [self.index[i] for i in row["_pair"]]
                row["_rating"] = setorder.FEEDBACK.get(frozenset(self.tracks[i].id for i in row["_pair"]), 0)
        return result

    def rate(self, a: int, b: int, value: int) -> dict:
        ta, tb = self.tracks[a], self.tracks[b]
        value = max(-1, min(1, value))
        key = frozenset((ta.id, tb.id))
        if value:
            setorder.FEEDBACK[key] = value
        else:
            setorder.FEEDBACK.pop(key, None)
        rec = {"a": ta.id, "b": tb.id, "value": value, "pair": [ta.display, tb.display], "scores": scores(ta, tb), "at": int(time.time())}
        self.rated.append(rec)
        self.out.mkdir(parents=True, exist_ok=True)
        with open(self.out / "ratings.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        self.refit()
        return {"ok": True, "ratings": len([r for r in self.rated if r.get("value")]), "learning": bool(self.model)}

    def save_kit(self, raw: dict) -> dict:
        self.kit = Equipment.from_dict(raw)
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "profile.json").write_text(json.dumps(self.kit.to_dict(), indent=1), encoding="utf-8")
        return self.kit.to_dict()

    def gig(self, playlist: int, arc: str) -> dict:
        name, ordered = self.ordered(playlist, arc)
        return {"playlist": name, "checks": gig.readiness(ordered, {t.id: t.file for t in self.tracks if t.file}, self.lib.status)}

    def pack_check(self, playlist: int, arc: str, to: str) -> dict:
        """Everything that would stop this set playing from this drive, worst first. Changes nothing."""
        name, ordered = self.ordered(playlist, arc)
        files = {t.id: t.file for t in self.tracks if t.file}
        checks = gig.readiness(ordered, files, self.lib.status)
        to = to.strip().strip('"')
        if to:
            checks += gig.usb_checks(to, [files[t.id] for t in ordered if t.id in files])
        left_out = len({t.id for t in self.playlists[playlist][1]}) - len(ordered)
        if left_out:
            checks.append({"level": "warn", "text": f"{left_out} tracks on this playlist have no tempo yet, so they are not in the set order. Press 'Match, check and listen' first."})
        checks.sort(key=lambda c: {"bad": 0, "warn": 1, "ok": 2}[c["level"]])
        return {"playlist": name, "checks": checks, "drives": gig.drives(), "blocked": any(c["level"] == "bad" for c in checks), "to": to}

    def pack(self, playlist: int, arc: str, to: str, level: str, force: bool) -> dict:
        res = self.pack_check(playlist, arc, to)
        if not res["to"] or not os.path.isdir(res["to"]):
            return dict(res, error="Choose a drive or paste a folder path first.")
        if res["blocked"] and not force:
            return dict(res, error="Not packed: fix the items marked FIX first, or tick 'pack what is there anyway'.")
        name, ordered = self.ordered(playlist, arc)
        report = gig.pack_verified(name, ordered, {t.id: t.file for t in self.tracks if t.file}, Path(res["to"]), level if level in LEVELS else "blend", self.kit)
        return dict(res, report=report)

    # ------------------------------------------------------------------ tricks
    def tricks_json(self) -> dict:
        rows = []
        for k in self.tricks:
            if k.a in self.index and k.b in self.index:
                rows.append(dict(k.to_dict(), na=self.index[k.a], nb=self.index[k.b]))
        last = {}
        for r in self.rated:
            last[frozenset((r["a"], r["b"]))] = r
        return {"tricks": rows, "playbook": tricks.playbook(self.tricks, [r for r in last.values() if r.get("value")])}

    def trick_action(self, action: str, raw: dict) -> dict:
        if action == "save":
            a, b = self.tracks[int(raw["a"])], self.tracks[int(raw["b"])]
            for k in self.tricks:
                if k.a == a.id and k.b == b.id:
                    return self.tricks_json()
            self.tricks.append(tricks.create(a, b, self.kit, str(raw.get("technique", "")), str(raw.get("origin", ""))))
        else:
            k = next((k for k in self.tricks if k.id == raw.get("id")), None)
            if k is None:
                return {"error": "That trick no longer exists."}
            if action == "update":
                try:
                    tricks.update(k, raw, {t.id: t.duration for t in self.tracks})
                except ValueError as e:
                    return dict(self.tricks_json(), error=str(e))
            elif action == "practise":
                k.practised += 1
                k.worked += 1 if raw.get("worked") else 0
            elif action == "delete":
                self.tricks.remove(k)
        tricks.save(self.out, self.tricks)
        return self.tricks_json()

    # ------------------------------------------------------------------ importing
    def import_file(self, name: str, kind: str, stream, length: int) -> dict:
        import hashlib

        name = safe_name(Path(unquote(name)).name)
        ext = Path(name).suffix.lower()
        if ext == ".csv":
            dest, what = self.out / "imports" / "playlists" / name, "playlist"
        elif ext == ".xml":
            dest, what = self.out / "imports" / "rekordbox.xml", "rekordbox"
        elif ext in AUDIO_EXT:
            dest, what = (self.out / "Mixes" if kind == "mix" else Path(config(self.out)["incoming"])) / name, "mix" if kind == "mix" else "audio"
        else:
            stream.read(length)
            return {"error": f"{name}: COLLIDE takes playlist CSVs, a rekordbox collection (.xml) and audio files."}
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{secrets.token_hex(6)}.upload")  # dot-file: the intake scan ignores it
        digest, got = hashlib.sha256(), 0
        try:
            with open(tmp, "wb") as fh:
                while got < length:
                    chunk = stream.read(min(1 << 20, length - got))
                    if not chunk:
                        break
                    fh.write(chunk)
                    digest.update(chunk)
                    got += len(chunk)
            if got != length:  # the browser or connection gave up part-way: keep nothing
                return {"error": f"{name}: the upload was interrupted ({got} of {length} bytes arrived). Nothing was saved; drop it again."}
            if what == "rekordbox":
                try:
                    if ET.parse(tmp).getroot().find("COLLECTION") is None:
                        raise ET.ParseError
                except ET.ParseError:
                    return {"error": f"{name} is not a rekordbox collection export (rekordbox: File > Export Collection in xml format)."}
                if dest.exists():  # keep the previous export; it is the only copy COLLIDE has of it
                    dest.replace(dest.with_name(f"rekordbox.previous-{int(time.time())}.xml"))
            elif what == "playlist" and "Track Name" not in tmp.read_bytes()[:400].decode("utf-8", "replace"):
                return {"error": f"{name} does not look like an Exportify playlist (no 'Track Name' column)."}
            if dest.exists() and what != "rekordbox":
                same = hashlib.sha256(dest.read_bytes()).hexdigest() == digest.hexdigest() if dest.stat().st_size == got else False
                if same:
                    return {"ok": what, "name": name, "note": "already here (identical file), so nothing was added"}
                if what == "playlist":  # same playlist exported again: keep the old one beside it, use the new one
                    dest.replace(dest.with_name(f"{dest.stem}.previous-{int(time.time())}.bak"))
                else:  # a different audio file with the same name must not replace the first
                    n = 2
                    while dest.with_name(f"{Path(name).stem} ({n}){ext}").exists():
                        n += 1
                    dest = dest.with_name(f"{Path(name).stem} ({n}){ext}")
            os.replace(tmp, dest)
            return {"ok": what, "name": dest.name}
        finally:
            if tmp.exists():
                tmp.unlink()

    def add_music(self, path: str) -> dict:
        path = path.strip().strip('"')
        if not os.path.isdir(path):
            return {"error": "That folder does not exist on this computer. Paste the full path, e.g. D:\\Music\\DJ."}
        cfg = config(self.out)
        cfg["music"] = sorted(set(cfg.get("music", [])) | {str(Path(path).resolve())})
        save_config(self.out, cfg)
        return {"ok": True, "music": cfg["music"]}

    # ------------------------------------------------------------------ the built-in folder watcher
    def watching(self) -> bool:
        return bool(config(self.out).get("watch"))

    def set_watch(self, on: bool) -> dict:
        cfg = config(self.out)
        cfg["watch"] = bool(on)
        save_config(self.out, cfg)
        self.watch_note = "Watching your Incoming folder." if on else "Paused. Nothing is checked until you resume or press the button."
        return {"watch": bool(on), "note": self.watch_note}

    def watch_once(self) -> int:
        """One quiet look at the Incoming folder. Returns how many files were handled."""
        if self.job["running"]:
            return 0
        it = Intake(self.out, self.extra, say=lambda *_: None)
        try:
            n = it.scan()
            r = it.run()
            handled = 0 if r.get("busy") else r.get("processed", 0)
            if n or handled:
                it.copy_pending()
                it.write_reports()
        finally:
            it.close()
        if handled:
            self.reload()
            self.watch_note = f"{time.strftime('%H:%M')}: checked {handled} new file{'s' if handled != 1 else ''}."
        return handled

    def _watch_loop(self, every: float = 20.0) -> None:
        while True:
            time.sleep(every)
            try:
                if self.watching():
                    self.watch_once()
                inst = rblink.install()
                if inst["found"] and rblink.read_status(self.out / "rekordbox").get("signature") != [list(s) for s in rblink._signature(Path(inst["db_dir"]))]:
                    self.reload()  # Rekordbox's library changed: take a fresh snapshot
            except Exception as e:  # the watcher must never take the app down
                self.watch_note = f"Watcher paused itself after an error: {type(e).__name__}: {e}"

    def set_source(self, file_id: int, source: str, note: str) -> dict:
        it = Intake(self.out, self.extra, copy=False, say=lambda *_: None)
        try:
            msg = it.set_source(file_id, source, note)
        finally:
            it.close()
        self.reload()
        return {"message": msg, "sources": self.extra_state["sources"]}

    def decide(self, file_id, approve: bool) -> dict:
        it = Intake(self.out, self.extra, say=self.say)
        try:
            msg = it.decide_many(file_id, approve) if isinstance(file_id, list) else it.decide(file_id, approve)
            if approve:
                it.run()
                it.copy_pending()
            it.write_reports()
        finally:
            it.close()
        self.reload()
        return {"message": msg, "progress": self.progress, "review": self.review}

    def say(self, msg: str) -> None:
        self.job["log"] = (self.job["log"] + [str(msg).strip()])[-40:]

    def start_job(self) -> dict:
        if self.job["running"]:
            return self.job
        self.job = {"running": True, "log": ["Starting ..."], "finished": 0}

        def work():
            it = None
            try:
                it = Intake(self.out, self.extra, say=self.say)
                n = it.scan()
                self.say(f"Checking your files: {n} new or changed ...")
                r = it.run_settled()
                if r.get("busy"):
                    self.say("Another COLLIDE (the watcher?) is already checking this library; it will finish the queue.")
                it.copy_pending()
                it.write_reports()
                p = it.progress()
                self.say(f"Requested {p['requested']}: verified {p['verified']}, awaiting your review {p['review']}, waiting {p['waiting']}, missing {p['missing']}.")
                if p["queued"]:
                    self.say(f"{p['queued']} files are not finished: still being written, or waiting for a check (Defender, FFmpeg) that could not run. They are tried again automatically.")
                if not p["ffmpeg"]:
                    self.say("FFmpeg is not installed, so nothing can be verified or listened to. Install it and press the button again.")
                it.close()
                it = None
                self.reload()
                if quality.ffmpeg():
                    self.say(f"Listening to your audio ({sum(1 for t in self.tracks if t.file)} linked files; new ones only) ...")
                    heard = analyse_library(self.lib, self.say)
                    self.reload()
                    self.say(f"Finished. Listened to {heard} new tracks; {self.lib.analysed} analysed in total.")
            except Exception as e:
                self.say(f"Stopped: {type(e).__name__}: {e}")
            finally:
                if it is not None:
                    it.close()
                self.job["running"] = False
                self.job["finished"] = int(time.time())

        threading.Thread(target=work, daemon=True).start()
        return self.job

    def rekordbox(self, profile: str, apply: bool) -> dict:
        from . import rekordbox as rb
        from .store import Store

        if self.lib.xml is None:
            return {"error": "Drop your rekordbox collection export in first (rekordbox: File > Export Collection in xml format)."}
        if profile not in PROFILES:
            profile = "simple"
        usable = [t for t in self.tracks if t.bpm_eff]
        store = Store(self.out)
        try:
            return self._rekordbox(rb, store, usable, profile, apply)
        finally:
            store.close()

    def _rekordbox(self, rb, store, usable, profile: str, apply: bool) -> dict:
        plan, tree, _ = rb.make_plan(self.lib.xml, self.playlists, usable, profile, self.kit, self.tricks, rb.load_owned(store))
        out = {"profile": PROFILES[profile]["label"], "collection": plan.collection_size, "matched": plan.matched, "comments": len(plan.comments),
               "folder": plan.folder, "warnings": plan.warnings[:12],
               "playlists": [f"{n} ({len(ids)})" for n, ids in plan.playlists], "cues": len(plan.cues), "cues_skipped": plan.cues_skipped,
               "examples": [{"track": n, "was": o, "now": w} for _, n, o, w in plan.comments[:6]]}
        if apply:
            dest = self.out / "rekordbox-collide.xml"
            rb.apply_plan(plan, tree, dest)
            problems = rb.verify(self.lib.xml, dest, plan)
            if problems:
                dest.unlink()
                return dict(out, error="Stopped: the safety check found unexpected changes, so no file was kept. " + "; ".join(problems[:4]))
            rb.save_owned(store, plan)
            out["written"] = str(dest)
        return out

    def waveform(self, n: int, buckets: int = 700) -> list[float]:
        t = self.tracks[n]
        r = self.rh(t)
        if r and r.get("peaks"):
            return r["peaks"]
        if t.id in self.peaks:
            return self.peaks[t.id]
        peaks: list[float] = []
        if t.file and quality.ffmpeg():
            try:
                import numpy as np

                pcm = subprocess.run(
                    [quality.ffmpeg(), "-v", "error", "-nostdin", "-i", t.file, "-map", "0:a:0", "-ac", "1", "-ar", "4000", "-f", "s16le", "-"],
                    capture_output=True, timeout=120,
                ).stdout
                x = np.abs(np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32))
                if len(x) >= buckets:
                    x = x[: len(x) // buckets * buckets].reshape(buckets, -1).max(axis=1)
                    peaks = [round(float(v), 3) for v in x / (x.max() or 1)]
            except Exception:
                peaks = []
        self.peaks[t.id] = peaks
        return peaks


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def allowed(self, write: bool) -> bool:
            """Refuse anything that is not this page talking to this server.
            Host check: stops a web page reaching the server under another name (DNS rebinding).
            Token on every change: other sites cannot read it, so they cannot make COLLIDE do things.
            Origin check: a second line of defence when the browser sends one."""
            host = (self.headers.get("Host") or "").lower()
            if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                return False
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in {f"http://{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost")}:
                return False
            if (self.headers.get("Sec-Fetch-Site") or "same-origin") not in ("same-origin", "none"):
                return False
            return not write or secrets.compare_digest(self.headers.get("X-Collide-Token") or "", app.token)

        def send_body(self, body: bytes, kind: str, code=200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, code=200):
            self.send_body(json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8", code)

        def send_audio(self, n: int):
            path = app.tracks[n].file
            if not path or not os.path.isfile(path):
                return self.send_json({"error": "no audio for this track"}, 404)
            size = os.path.getsize(path)
            start, end = 0, size - 1
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes="):
                a, _, b = rng[6:].partition("-")
                start = int(a) if a else max(size - int(b or 0), 0)
                end = min(int(b), size - 1) if a and b else size - 1
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with open(path, "rb") as fh:
                    fh.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = fh.read(min(65536, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if not self.allowed(write=False):
                return self.send_json({"error": "refused"}, 403)
            try:
                if url.path == "/":
                    self.send_body(DESK.read_bytes().replace(b"__COLLIDE_TOKEN__", app.token.encode()), "text/html; charset=utf-8")
                elif url.path == "/test":
                    self.send_body(TESTPAGE.read_bytes().replace(b"__COLLIDE_TOKEN__", app.token.encode()), "text/html; charset=utf-8")
                elif url.path == "/api/test/tracks":
                    self.send_json(app.test_tracks())
                elif url.path == "/api/test/ideas":
                    self.send_json(app.test_ideas(int(q["n"]), q.get("kind", "flow") if q.get("kind") in intent.INTENTS else "flow"))
                elif url.path == "/api/x/transition":
                    self.send_json(app.x_transition(int(q["a"]), int(q["b"])))
                elif url.path == "/api/x/bridge":
                    self.send_json(app.x_bridge(int(q["a"]), int(q["b"])))
                elif url.path == "/api/x/map":
                    self.send_json(app.x_map())
                elif url.path == "/api/x/surprise":
                    self.send_json(app.x_surprise(int(q["n"])))
                elif url.path == "/api/x/assist":
                    self.send_json(app.x_settings())
                elif url.path == "/api/x/next":
                    self.send_json(app.x_next(int(q["n"]), q.get("intent") if q.get("intent") in intent.INTENTS else "flow"))
                elif url.path == "/api/test/blind":
                    self.send_json(app.test_blind(int(q["n"]), q.get("kind") if q.get("kind") in intent.INTENTS else "flow"))
                elif url.path == "/api/test/pairs":
                    self.send_json(app.test_pairs("tempo" if q.get("kind") == "tempo" else "cross"))
                elif url.path == "/api/test/seeds":
                    self.send_json(app.test_seeds())
                elif url.path == "/api/test/count":
                    self.send_json({"count": len(testing.load(app.out / "tests.jsonl"))})
                elif url.path == "/api/test/report":
                    self.send_json(app.test_report())
                elif url.path == "/classic":
                    self.send_body(PAGE.read_bytes().replace(b"__COLLIDE_TOKEN__", app.token.encode()), "text/html; charset=utf-8")
                elif url.path == "/api/review":
                    self.send_json({"progress": app.progress, "review": app.review})
                elif url.path == "/api/state":
                    self.send_json(app.state())
                elif url.path == "/api/next":
                    self.send_json(app.next_up(int(q["n"]), q.get("level", "blend"), sort=q.get("sort", "auto")))
                elif url.path == "/api/compare":
                    self.send_json(app.compare(int(q["a"]), int(q["b"])))
                elif url.path == "/api/analysis":
                    self.send_json(app.analysis_state())
                elif url.path == "/api/order":
                    self.send_json(app.order(int(q.get("playlist", 0)), q.get("arc", "peak")))
                elif url.path == "/api/gig":
                    self.send_json(app.gig(int(q.get("playlist", 0)), q.get("arc", "peak")))
                elif url.path == "/api/feed":
                    self.send_json([dict(i, tracks=[app.index[t] for t in i["tracks"] if t in app.index]) for i in app.feed_items])
                elif url.path == "/api/tricks":
                    self.send_json(app.tricks_json())
                elif url.path == "/api/job":
                    self.send_json(app.job)
                elif url.path == "/api/missing":
                    self.send_json({"missing": app.extra_state["missing"], "overlap": app.extra_state["overlap"], "plan": app.extra_state["plan"]})
                elif url.path == "/api/pack":
                    self.send_json(app.pack_check(int(q.get("playlist", 0)), q.get("arc", "peak"), q.get("to", "")))
                elif url.path == "/api/soulseek":
                    self.send_json({"wishlist": soulseek.read(app.out)})
                elif url.path == "/api/sources":
                    self.send_json({"sources": app.extra_state["sources"]})
                elif url.path == "/gig-sheet":
                    name, ordered = app.ordered(int(q.get("playlist", 0)), q.get("arc", "peak"))
                    self.send_body(gig.gig_sheet(name, ordered, q.get("level", "blend"), app.kit).encode("utf-8"), "text/html; charset=utf-8")
                elif url.path.startswith("/api/peaks/"):
                    self.send_json(app.waveform(int(url.path.rsplit("/", 1)[1])))
                elif url.path.startswith("/audio/"):
                    self.send_audio(int(url.path.rsplit("/", 1)[1]))
                else:
                    self.send_json({"error": "not found"}, 404)
            except (ValueError, IndexError, KeyError):
                self.send_json({"error": "bad request"}, 400)

        def do_POST(self):
            url = urlparse(self.path)
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                return self.send_json({"error": "bad request"}, 400)
            if not self.allowed(write=True):
                return self.send_json({"error": "refused: this request did not come from the COLLIDE page"}, 403)
            try:
                if url.path == "/api/import":
                    q = {k: v[0] for k, v in parse_qs(url.query).items()}
                    if length > MAX_UPLOAD:
                        return self.send_json({"error": "That file is over 2 GB. For big libraries, add the folder by its path instead of dropping files."}, 413)
                    return self.send_json(app.import_file(q.get("name", "file"), q.get("kind", ""), self.rfile, length))
                raw = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(raw, dict):
                    raise ValueError
                if url.path.startswith("/api/move/"):
                    self.send_json(app.run_move(url.path.rsplit("/", 1)[1], raw))
                elif url.path == "/api/rate":
                    self.send_json(app.rate(int(raw["a"]), int(raw["b"]), int(raw["value"])))
                elif url.path == "/api/kit":
                    self.send_json(app.save_kit(raw))
                elif url.path.startswith("/api/trick/"):
                    self.send_json(app.trick_action(url.path.rsplit("/", 1)[1], raw))
                elif url.path == "/api/music":
                    self.send_json(app.add_music(str(raw.get("path", ""))))
                elif url.path == "/api/review":
                    ids = raw.get("ids")
                    self.send_json(app.decide([int(i) for i in ids][:500] if isinstance(ids, list) else int(raw["id"]), bool(raw.get("approve"))))
                elif url.path == "/api/pack":
                    self.send_json(app.pack(int(raw.get("playlist", 0)), str(raw.get("arc", "peak")), str(raw.get("to", "")), str(raw.get("level", "blend")), bool(raw.get("force"))))
                elif url.path == "/api/analysis":
                    self.send_json(app.analysis_set(raw))
                elif url.path == "/api/x/assist":
                    self.send_json(app.x_settings(raw))
                elif url.path == "/api/test/session":
                    self.send_json(app.test_session(raw))
                elif url.path == "/api/test/save":
                    self.send_json(app.test_save(raw))
                elif url.path == "/api/styles/get":
                    self.send_json(app.styles_get())
                elif url.path == "/api/soulseek":
                    self.send_json(app.soulseek_add([int(n) for n in raw.get("ns", [])][:2000], bool(raw.get("missing"))))
                elif url.path == "/api/crate/send":
                    self.send_json(app.crate_send(str(raw.get("name", "")), [int(n) for n in raw.get("ns", [])][:2000]))
                elif url.path == "/api/crate/order":
                    self.send_json(app.crate_order([int(n) for n in raw.get("ns", [])][:2000], str(raw.get("arc", "peak"))))
                elif url.path == "/api/rb/send":
                    self.send_json(app.rb_send(raw.get("playlist", 0), str(raw.get("arc", "peak"))))
                elif url.path == "/api/rb/sync":
                    app.reload()
                    self.send_json(app.rb_state())
                elif url.path == "/api/watch":
                    self.send_json(app.set_watch(bool(raw.get("on"))))
                elif url.path == "/api/source":
                    self.send_json(app.set_source(int(raw["id"]), str(raw.get("source", "")), str(raw.get("note", ""))[:500]))
                elif url.path == "/api/reload":
                    app.reload()
                    self.send_json({"ok": True})
                elif url.path == "/api/job":
                    self.send_json(app.start_job())
                elif url.path == "/api/rekordbox":
                    self.send_json(app.rekordbox(str(raw.get("profile", "simple")), bool(raw.get("apply"))))
                else:
                    self.send_json({"error": "not found"}, 404)
            except (ValueError, IndexError, KeyError, TypeError):
                self.send_json({"error": "bad request"}, 400)

    return Handler


def _open_window(url: str) -> None:
    """Open COLLIDE as its own window (Microsoft Edge 'app' mode: no tabs or address bar) when Edge is there;
    otherwise in the default browser. Either way it is the same local page."""
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""), os.environ.get("LocalAppData", "")):
            exe = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe" if base else None
            if exe and exe.is_file():
                try:
                    subprocess.Popen([str(exe), f"--app={url}", "--window-size=1320,880"])
                    return
                except OSError:
                    break
    webbrowser.open(url)


def serve(extra_playlists: list[str], out: Path, port: int = 8737, open_browser: bool = True) -> None:
    t0 = time.time()
    app = App(extra_playlists, out)
    timings = {"startup_s": round(time.time() - t0, 2)}

    def _diag():
        try:
            from . import diag

            diag.run(out, app, timings)
        except Exception as e:
            try:
                (Path(out) / "diagnostics.json").write_text(json.dumps({"error": f"{type(e).__name__}: {e}"}), encoding="utf-8")
            except OSError:
                pass

    threading.Thread(target=_diag, daemon=True).start()
    class Server(ThreadingHTTPServer):
        # Windows lets two programs bind the same port when "reuse" is on, and then either may answer.
        # That happened on the real laptop with 0.7 still running, so reuse is off on Windows.
        allow_reuse_address = os.name != "nt"

    server = None
    for p in range(port, port + 10):  # another COLLIDE (e.g. an older version) may already hold the usual port
        try:
            server = Server(("127.0.0.1", p), make_handler(app))
            port = p
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"No free port between {port} and {port + 9}. Close other COLLIDE windows and try again.")
    url = f"http://127.0.0.1:{port}/"
    try:
        (Path(out) / "running.json").write_text(json.dumps({"url": url, "pid": os.getpid(), "since": int(time.time())}), encoding="utf-8")
    except OSError:
        pass
    print(f"COLLIDE is running at {url}  ({len(app.tracks)} tracks). Leave this window open; press Ctrl+C to stop.", flush=True)
    if open_browser:
        _open_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
