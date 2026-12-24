"""The edge line: one thin line along the edge of the screen, over Rekordbox, while you play.

It never shows what Rekordbox already shows (BPM, key, time, waveform). It shows only:
  * the phrase filling up on the track that is playing, so the next 8-bar line is felt, not counted;
  * a glow in the last bars before that line when the next track is loaded and waiting;
  * red while both tracks' basslines are playing together;
  * one word for a moment after the next track comes in: PERFECT, GOOD, EARLY or LATE, and whether it hit the phrase.
Level decides how much is shown (FLOW all of it, CHAOS only the clash warning).

Input is the set log the deck reader writes (see setlog.py). Read-only towards Rekordbox. Click the line to hide it
for a minute; right-click to close.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import judge, setlog

INK, PINK, TEAL, RED, DIM = "#0D0F12", "#FF5C8A", "#38D9A9", "#FF3B30", "#2A2E36"
GLOW_BARS = 4
SHOW_WORD = 4.0  # seconds the verdict stays up
LEVELS = {  # what each level shows
    "FLOW": {"phrase", "glow", "clash", "word"},
    "BLEND": {"phrase", "glow", "clash", "word"},
    "COLLISION": {"glow", "clash", "word"},
    "CHAOS": {"clash"},
}


class Live:
    """Turns the latest deck readings into what the line should show. Pure: no window, no files."""

    def __init__(self, grid_for=None, map_for=None, level: str = "FLOW"):
        self.grid_for = grid_for or (lambda name, bpm: None)
        self.map_for = map_for or (lambda name: None)
        self.level = level if level in LEVELS else "FLOW"
        self.rows: list[dict] = []
        self.word = None  # (until, verdict dict, b name)
        self.judged: set = set()

    def add(self, rows: list[dict]) -> None:
        self.rows.extend(rows)
        cut = (self.rows[-1]["t"] - 900) if self.rows else 0  # keep the last 15 minutes: enough for one blend
        if self.rows and self.rows[0]["t"] < cut:
            self.rows = [r for r in self.rows if r["t"] >= cut]

    def _grid(self, play: setlog.Play) -> judge.Grid:
        orig = play.samples[-1][2] / (play.samples[-1][3] or 1) if play.samples else 120.0
        g = self.grid_for(play.name, orig)
        return g if g is not None else judge.Grid.from_bpm(orig or 120.0)

    def state(self, now: float | None = None) -> dict:
        if not self.rows:
            return {"show": False}
        now = now if now is not None else self.rows[-1]["t"]
        rows = [r for r in self.rows if r["t"] <= now + 0.01]
        ps = setlog.plays(rows)
        playing = [p for p in ps if now - p.end < 1.2]
        st = {"show": bool(playing), "level": self.level, "fill": 0.0, "glow": 0.0, "clash": False, "word": None, "next": None}
        if not playing:
            return st
        a = min(playing, key=lambda p: p.start)  # on air the longest
        rate = a.samples[-1][3] if a.samples else 1.0
        pos = a.pos(now)
        if pos is None:
            return st
        ga = self._grid(a)
        nl = judge.next_line(ga, pos, rate)
        st["fill"] = nl["fill"]
        st["bars_left"] = nl["bars_left"]
        last = {}
        for r in rows:
            last[r["deck"]] = r
        waiting = [r for d, r in last.items() if d != a.deck and r.get("title") and not any(p.deck == d and now - p.end < 1.2 for p in playing)]
        if waiting:
            st["next"] = waiting[0].get("title")
            if nl["bars_left"] <= GLOW_BARS:
                st["glow"] = round(1 - (nl["beats_left"] / (GLOW_BARS * 4)), 3)
        # a track that just came in on another deck: judge it once
        for b in playing:
            if b is a or (b.deck, b.title, round(b.start, 1)) in self.judged:
                continue
            self.judged.add((b.deck, b.title, round(b.start, 1)))
            pa = a.pos(b.start)
            if pa is not None and now - b.start < SHOW_WORD + 3:  # a play counts after 2 s of moving
                v = judge.verdict(ga, pa, self._grid(b), b.cue, rate)
                self.word = (now + SHOW_WORD, v, b.title)
        if self.word and now <= self.word[0]:
            v = self.word[1]
            st["word"] = v["word"].upper() + (" · PHRASE" if v["on_phrase"] else "")
            st["word_good"] = v["word"] in ("perfect", "good")
        # bass clash: both playing and both bass maps say bass in the current bar
        if len(playing) >= 2:
            on = []
            for p in playing[:2]:
                m = self.map_for(p.name)
                if not m or m.get("error") or m.get("pending"):
                    break
                q = p.pos(now)
                if q is None:
                    break
                i = sum(1 for t in m["bars"] if t <= q + 0.05) - 1
                on.append(0 <= i < len(m["on"]) and m["on"][i])
            st["clash"] = len(on) == 2 and all(on)
        shown = LEVELS[self.level]
        if "phrase" not in shown:
            st["fill"] = 0.0
        if "glow" not in shown:
            st["glow"] = 0.0
        if "word" not in shown:
            st["word"] = None
        if "clash" not in shown:
            st["clash"] = False
        return st


def colour(st: dict) -> tuple[str, str]:
    """(line colour, filled-part colour) for the state."""
    if st.get("clash"):
        return RED, RED
    if st.get("word"):
        return (TEAL, TEAL) if st.get("word_good") else (PINK, PINK)
    if st.get("glow"):
        return _mix(DIM, PINK, st["glow"]), TEAL
    return DIM, PINK


def _mix(c1: str, c2: str, k: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * k):02x}" for x, y in zip(a, b))


class Tail:
    """New lines of the set log since the last call."""

    def __init__(self, path: Path):
        self.path, self.at = Path(path), 0

    def read(self) -> list[dict]:
        try:
            with open(self.path, "rb") as f:
                f.seek(self.at)
                data = f.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.at += end + 1
        rows = []
        for line in data[:end].decode("utf-8", "replace").splitlines():
            try:
                r = json.loads(line)
                if isinstance(r, dict) and {"t", "deck", "elapsed"} <= r.keys():
                    rows.append(r)
            except ValueError:
                pass
        return rows


def run(log: Path, live: Live, edge: str = "bottom", thickness: int = 4) -> None:  # pragma: no cover - needs a screen
    """The always-on-top strip. Windows: it sits on the screen edge over Rekordbox and takes no keyboard focus."""
    import tkinter as tk

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    word_h = 20
    tall = thickness + word_h
    y = sh - tall if edge == "bottom" else 0
    root.geometry(f"{sw}x{tall}+0+{y}")
    try:
        root.attributes("-transparentcolor", "#010101")  # Windows: everything this colour is see-through
        bg = "#010101"
    except tk.TclError:
        bg = INK
    root.configure(bg=bg)
    c = tk.Canvas(root, width=sw, height=tall, bg=bg, highlightthickness=0)
    c.pack()
    tail = Tail(log)
    hidden = {"until": 0.0}
    c.bind("<Button-1>", lambda e: hidden.update(until=time.time() + 60))
    c.bind("<Button-3>", lambda e: root.destroy())

    def tick():
        try:
            draw()
        except Exception as e:  # the line must never take anything down with it; it just goes blank for a moment
            c.delete("all")
            print("edge line:", type(e).__name__, e)
        root.after(100, tick)

    def draw():
        live.add(tail.read())
        st = live.state(time.time())
        c.delete("all")
        if st.get("show") and time.time() > hidden["until"]:
            line, fill = colour(st)
            ly = tall - thickness if edge == "bottom" else 0
            c.create_rectangle(0, ly, sw, ly + thickness, fill=line, width=0)
            if st.get("fill") and not st.get("clash") and not st.get("word"):
                c.create_rectangle(0, ly, int(sw * st["fill"]), ly + thickness, fill=fill, width=0)
            if st.get("word"):
                wy = ly - word_h // 2 if edge == "bottom" else thickness + word_h // 2
                c.create_text(sw // 2, wy, text=st["word"], fill=line, font=("Segoe UI Semibold", 10))
            elif st.get("clash"):
                wy = ly - word_h // 2 if edge == "bottom" else thickness + word_h // 2
                c.create_text(sw // 2, wy, text="TWO BASSLINES", fill=RED, font=("Segoe UI Semibold", 10))

    tick()
    root.mainloop()


def resolver(out: Path):  # pragma: no cover - needs Rekordbox's files
    """grid_for and map_for (None for an unknown track, {"pending": True} while its map is made) from COLLIDE's Rekordbox snapshot: Rekordbox's own beatgrid, and a bass map computed once per
    track in the background (a few seconds) and kept in bass.json. Looks tracks up by "artist - title" as the deck shows it."""
    from ..intel import bass
    from .. import rblink

    data = rblink.load(Path(out) / "rekordbox") or {"tracks": []}
    inst = rblink.install()
    by_name = {}
    for t in data["tracks"]:
        by_name.setdefault(f"{t['artist']} - {t['title']}" if t["artist"] else t["title"], t)
        by_name.setdefault(t["title"], t)
    cache_file = Path(out) / "bass.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
        cache = {k: v for k, v in cache.items() if isinstance(v, dict) and v.get("version") == bass.VERSION}
    except Exception:
        cache = {}
    grids: dict = {}
    busy: set = set()

    def raw_grid(t):
        if not t or not t.get("anlz") or not inst.get("db_dir"):
            return None
        f = Path(inst["db_dir"]) / "share" / t["anlz"].lstrip("/\\")
        if not f.is_file():
            return None
        from pyrekordbox import anlz

        nums, _, times = anlz.AnlzFile.parse_file(str(f)).get_tag("PQTZ").get()
        return times, nums

    def grid_for(name, bpm):
        if name not in grids:
            try:
                g = raw_grid(by_name.get(name))
                grids[name] = judge.Grid(*map(__import__("numpy").asarray, g)) if g else None
            except Exception:
                grids[name] = None
        return grids[name]

    def work(name, t):
        try:
            g = raw_grid(t)
            m = bass.bass_map(t["path"], g[0] if g else None, g[1] if g else None, t.get("bpm") or 0)
        except Exception as e:
            m = {"version": bass.VERSION, "error": str(e)[:100]}
        cache[t["path"]] = m
        try:
            cache_file.write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
        busy.discard(name)

    def map_for(name):
        t = by_name.get(name)
        if not t or not t.get("exists"):
            return None
        m = cache.get(t["path"])
        if m is None and name not in busy:
            busy.add(name)
            threading.Thread(target=work, args=(name, t), daemon=True).start()
        return m if m is not None else {"pending": True}

    return grid_for, map_for


def simulate(path: Path, speed: float = 1.0) -> None:
    """Write a made-up two-track blend to a set log in real time, to try the edge line without Rekordbox."""
    bar = 240 / 128
    t0 = time.time()
    a_start, b_start = t0 + 2, t0 + 2 + 24 * bar / speed
    with open(path, "a", encoding="utf-8") as f:
        while True:
            now = time.time()
            if now > b_start + 20 * bar / speed:
                break
            ea = max(0.0, (now - a_start) * speed) + 64 * bar - 24 * bar
            eb = max(0.0, (now - b_start) * speed)
            for d, title, e in ((1, "Alpha", ea), (2, "Bravo", eb)):
                f.write(json.dumps({"t": round(now, 3), "deck": d, "title": title, "artist": "", "elapsed": round(e, 1), "bpm": 128.0 * speed, "orig_bpm": 128.0}) + "\n")
            f.flush()
            time.sleep(0.2)
