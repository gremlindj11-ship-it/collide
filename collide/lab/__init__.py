"""COLLIDE Lab: experimental features, isolated from the core.

Rules of the lab:
  * Lab code may import from the core. The core never imports a lab module directly.
  * Each experiment is one module that registers itself with @experiment.
  * An experiment that fails to import or crashes is reported and skipped; nothing else breaks.
  * Every experiment returns the same shape: {"summary": str, "columns": [...], "rows": [...]}
    so the command line and the web interface can show any experiment without knowing about it.
"""
from __future__ import annotations

import importlib
import inspect
import pkgutil
from dataclasses import dataclass
from typing import Callable

from ..core import Track
from ..setorder import DEFAULT_KIT, Equipment, difficulty, explain, scores, transition


@dataclass
class Experiment:
    name: str
    title: str
    description: str
    params: list[dict]  # [{"name", "label", "type": "track"|"int"|"choice", "default", "choices", "optional"}]
    needs: str  # "playlists" or "audio"
    stage: str  # "working", "prototype" or "planned"
    run: Callable


REGISTRY: dict[str, Experiment] = {}

# Named moves that are designed but need the audio analysis layer first (docs/EXPERIMENTS.md).
PLANNED = [
    ("Wordplay", "Find a word, rhyme or phrase across your tracks, in any language, and jump to the moment it is said."),
    ("Call and response", "Find where one track could answer, interrupt or finish another."),
    ("Negative space", "Tracks whose gaps fit together: one is busy exactly where the other is empty."),
    ("Double drop", "Two drops that land together without the basslines fighting."),
    ("Frankenstein", "Drums from one track, bass from another, vocal from a third. Auditioned for you."),
    ("Ancestry", "A family tree of tracks that share a sample, break or melody."),
    ("Mutation", "Take a set you like and generate stranger and stranger versions of it."),
    ("Describe it", "Search by sound: 'dark rolling bassline, hardly any vocals'."),
]
BROKEN: dict[str, str] = {}


def experiment(name, title, description, params=(), needs="playlists", stage="prototype"):
    def register(fn):
        REGISTRY[name] = Experiment(name, title, description, list(params), needs, stage, fn)
        return fn

    return register


def load_all() -> dict[str, Experiment]:
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_"):
            continue
        try:
            importlib.import_module(f"{__name__}.{mod.name}")
        except Exception as e:
            BROKEN[mod.name] = f"{type(e).__name__}: {e}"
    return REGISTRY


def run(name: str, tracks: list[Track], params: dict, level: str = "blend", kit: Equipment = DEFAULT_KIT) -> dict:
    if name not in REGISTRY:
        return {"error": f"No move called '{name}'."}
    try:
        fn = REGISTRY[name].run
        accepts = inspect.signature(fn).parameters
        if "level" in accepts:
            params = dict(params, level=level)
        if "kit" in accepts:
            params = dict(params, kit=kit)
        result = fn(tracks, **params)
    except Exception as e:
        return {"error": f"{REGISTRY[name].title} failed: {type(e).__name__}: {e}"}
    by_id = {t.id: t for t in tracks}
    for row in result.get("rows", []):  # attach the four separate scores to anything that is a pair
        a, b = by_id.get(row.get("_prev") or row.get("_id")), by_id.get(row.get("_id2") or (row.get("_id") if row.get("_prev") else None))
        if a and b and a is not b:
            row["_scores"] = scores(a, b)
            row["_plain"] = row.get("_plain") or explain(a, b, kit)
            row["_pair"] = [a.id, b.id]
    return result


def track_row(t: Track, **extra) -> dict:
    row = {
        "_id": t.id,
        "Artist(s)": t.artist,
        "Title": t.title + (f" ({t.version})" if t.version else ""),
        "BPM": round(t.bpm_eff) if t.bpm_eff else "",
        "Key": t.camelot,
    }
    row.update(extra)
    return row


def chain_rows(path: list[Track]) -> list[dict]:
    rows = []
    for i, t in enumerate(path):
        if i:
            cost, note = transition(path[i - 1], t)
            extra = {"Mix in from previous": note, "_difficulty": difficulty(path[i - 1], t), "_prev": path[i - 1].id}
        else:
            cost, extra = 0.0, {"Mix in from previous": "start", "_plain": "Start here."}
        rows.append(track_row(t, **extra, _cost=round(cost, 2)))
    return rows
