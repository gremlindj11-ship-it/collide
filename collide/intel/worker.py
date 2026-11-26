"""Background listening: analyses tracks one at a time, at low priority, and stops while Rekordbox is open
(unless you allow it), so it never competes with a performance. Results are cached by file (size + time), so
each file is analysed once; a changed file is analysed again."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from . import rhythm, styles


def _low_priority() -> None:
    try:
        if os.name == "nt":
            import ctypes

            ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -2)  # THREAD_PRIORITY_LOWEST
        else:
            os.nice(5)
    except Exception:
        pass


class Worker:
    def __init__(self, out: Path, rekordbox_running, grid_for):
        self.out = Path(out)
        self.path = self.out / "rhythm.json"
        self.running_rb = rekordbox_running
        self.grid_for = grid_for  # path -> (beat times, beat numbers) or None
        self.cache = self._load()
        self.todo: list[tuple[str, str, float]] = []
        self.state = {"done": 0, "total": 0, "status": "idle", "current": "", "paused_reason": ""}
        self.allow_during_rekordbox = False
        self.paused = False
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.changed = 0
        self.model_dir = self.out / "models"
        self.spath = self.out / "styles.json"
        self.scache = self._sload()
        self.stodo: list[tuple[str, str]] = []
        self.styler = None
        self.sstate = {"done": 0, "total": 0, "model": styles.available(self.model_dir), "error": ""}
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        """Finish the current track, write both caches, and end the thread (on quit, and in tests)."""
        self._stop.set()
        self._thread.join(timeout)
        with self.lock:
            self._save()
            self._ssave()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("version") == rhythm.VERSION}
        except Exception:
            return {}

    def _sload(self) -> dict:
        try:
            d = json.loads(self.spath.read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("version") == styles.VERSION}
        except Exception:
            return {}

    def _ssave(self) -> None:
        tmp = self.spath.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.scache), encoding="utf-8")
        os.replace(tmp, self.spath)

    def get_style(self, path: str) -> dict | None:
        k = self.key(path) if path else None
        r = self.scache.get(k) if k else None
        return r if r and not r.get("error") else None

    def model_ready(self) -> None:
        self.sstate["model"] = styles.available(self.model_dir)
        self.queue(getattr(self, "_items", []))

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cache), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def key(path: str) -> str | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return f"{os.path.normcase(path)}|{st.st_size}|{st.st_mtime_ns}"

    def get(self, path: str) -> dict | None:
        k = self.key(path) if path else None
        return self.cache.get(k) if k else None

    def queue(self, items: list[tuple[str, float, bool]]) -> None:
        """items: (path, bpm hint, needs a key). Only files not analysed yet are queued."""
        with self.lock:
            self._items = list(items)
            todo = []
            self.need_key = {}
            self.stodo = [(p, k) for p, k in ((p, self.key(p)) for p, _, _ in items) if k and k not in self.scache] if self.sstate["model"] else []
            self.sstate.update(total=len(self.stodo), done=0)
            for p, bpm, nk in items:
                k = self.key(p)
                if k and k not in self.cache:
                    todo.append((p, k, bpm))
                    self.need_key[k] = nk
            self.todo = todo
            self.state.update(total=len(todo), done=0)

    def _run(self) -> None:
        _low_priority()
        while not self._stop.is_set():
            try:
                with self.lock:
                    job = self.todo[0] if self.todo else None
                    sjob = self.stodo[0] if self.stodo and not job else None
                if job is None and sjob is not None and not self.paused and (self.allow_during_rekordbox or not self.running_rb()):
                    self._style_one(*sjob)
                    continue
                if job is None:
                    self.state.update(status="idle" if not self.paused else "paused", current="")
                    self._stop.wait(3)
                    continue
                if self.paused:
                    self.state.update(status="paused", paused_reason="paused by you")
                    self._stop.wait(2)
                    continue
                if not self.allow_during_rekordbox and self.running_rb():
                    self.state.update(status="paused", paused_reason="Rekordbox is open")
                    self._stop.wait(10)
                    continue
                path, k, bpm = job
                self.state.update(status="analysing", current=os.path.basename(path), paused_reason="")
                grid = None
                try:
                    grid = self.grid_for(path)
                except Exception:
                    grid = None
                try:
                    r = rhythm.analyse(path, grid[0] if grid else None, grid[1] if grid else None, bpm)
                    if self.need_key.get(k) and not r.get("error"):
                        from .analysis import analyse_file  # COLLIDE's own key estimate, only where Rekordbox has none

                        a = analyse_file(path, r.get("seconds", 0))
                        if a.key:
                            r.update(key=a.key, key_conf=round(a.key_conf, 3), key_alt=a.key_alt)
                except Exception as e:
                    r = {"version": rhythm.VERSION, "error": f"{type(e).__name__}: {str(e)[:100]}"}
                with self.lock:
                    self.cache[k] = r
                    if self.todo and self.todo[0][1] == k:
                        self.todo.pop(0)
                    self.state["done"] += 1
                    self.changed += 1
                if self.state["done"] % 5 == 0 or not self.todo:
                    self._save()
                time.sleep(0.3)  # breathing room for everything else on the laptop
            except Exception:
                self._stop.wait(5)

    def _style_one(self, path: str, k: str) -> None:
        self.state.update(status="analysing", current="style: " + os.path.basename(path), paused_reason="")
        try:
            if self.styler is None:
                self.styler = styles.Styles(self.model_dir)
            r = self.styler.analyse(path)
        except Exception as e:
            r = {"version": styles.VERSION, "error": f"{type(e).__name__}: {str(e)[:100]}"}
            self.sstate["error"] = r["error"]
        with self.lock:
            self.scache[k] = r
            if self.stodo and self.stodo[0][1] == k:
                self.stodo.pop(0)
            self.sstate["done"] += 1
            self.changed += 1
        if self.sstate["done"] % 5 == 0 or not self.stodo:
            self._ssave()
        time.sleep(0.5)
