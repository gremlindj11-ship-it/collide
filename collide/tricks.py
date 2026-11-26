"""Tricks: musical discoveries you keep. Two tracks, where to do it, how, and your notes.

A Trick is yours: saved from any suggestion, edited freely, practised, and sent to rekordbox.
Stored as plain JSON in <out>/tricks.json so it can be read, backed up or shared.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .core import Track
from .setorder import DEFAULT_KIT, Equipment, difficulty, explain, key_penalty, tempo_gap, transition


@dataclass
class Trick:
    id: str
    name: str
    a: str  # track id playing first
    b: str  # track id coming in
    technique: str = ""
    out_at: float | None = None  # seconds into track A where the move starts (optional)
    in_at: float | None = None  # seconds into track B to start from (optional)
    difficulty: str = ""
    needs: list[str] = field(default_factory=list)  # equipment this relies on
    note: str = ""
    practised: int = 0
    worked: int = 0  # how many of those practice runs you marked as working
    origin: str = ""  # which move or view it was saved from
    created: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def needs_for(a: Track, b: Track, technique: str = "") -> list[str]:
    gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
    need = []
    if gap > 0.08:
        need.append("echo or a clean cut")
    elif gap > 0.06:
        need.append(f"tempo fader of at least ±{round(gap * 100) + 1}%")
    if "ratio" in technique.lower() or "loop" in technique.lower():
        need.append("loops")
    if key_penalty(a.camelot, b.camelot)[0] > 0.5:
        need.append("EQ (bass swap)")
    return need


def load(out: Path) -> list[Trick]:
    """A damaged tricks file is set aside (never silently overwritten) and an empty list returned."""
    path = out / "tricks.json"
    if not path.exists():
        return []
    try:
        return [Trick(**t) for t in json.loads(path.read_text(encoding="utf-8"))]
    except Exception:
        path.replace(out / f"tricks.damaged-{int(time.time())}.json")
        return []


def save(out: Path, tricks: list[Trick]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "tricks.tmp"
    tmp.write_text(json.dumps([t.to_dict() for t in tricks], indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out / "tricks.json")  # written whole or not at all


def create(a: Track, b: Track, kit: Equipment = DEFAULT_KIT, technique: str = "", origin: str = "", name: str = "") -> Trick:
    technique = technique or f"{explain(a, b, kit)} ({transition(a, b)[1]})"
    return Trick(id=uuid.uuid4().hex[:10], name=name or f"{a.title} into {b.title}", a=a.id, b=b.id, technique=technique,
                 difficulty=difficulty(a, b), needs=needs_for(a, b, technique), origin=origin, created=int(time.time()))


def parse_time(text) -> float | None:
    """'1:32', '92', '1:32.5' -> seconds. Empty -> None. Raises ValueError on anything that is not a
    sensible time (negative, infinite, not a number, more than three parts)."""
    s = str(text if text is not None else "").strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) > 3:
        raise ValueError(f"'{s}' is not a time. Use minutes:seconds, like 3:12.")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        raise ValueError(f"'{s}' is not a time. Use minutes:seconds, like 3:12.") from None
    if any(not math.isfinite(n) or n < 0 for n in nums) or any(n >= 60 for n in nums[1:]):
        raise ValueError(f"'{s}' is not a time. Use minutes:seconds, like 3:12.")
    return round(sum(v * 60**i for i, v in enumerate(reversed(nums))), 2)


def update(trick: Trick, raw: dict, durations: dict[str, float] | None = None) -> Trick:
    """Apply edits. Times are checked first; if any is invalid nothing at all is changed (ValueError)."""
    times = {}
    for key, tid, which in (("out_at", trick.a, "the first track"), ("in_at", trick.b, "the second track")):
        if key in raw:
            t = parse_time(raw[key])
            length = (durations or {}).get(tid) or 0
            if t is not None and length and t > length:
                raise ValueError(f"{raw[key]} is past the end of {which} (it is {int(length // 60)}:{int(length % 60):02d} long).")
            times[key] = t
    for k in ("name", "technique", "note"):
        if k in raw:
            setattr(trick, k, str(raw[k])[:600])
    for k, v in times.items():
        setattr(trick, k, v)
    return trick


def playbook(tricks: list[Trick], ratings: list[dict]) -> dict:
    """What your saved tricks and thumbs say about how you play. Only reports what there is
    enough evidence for; says so when there is not."""
    liked = [r for r in ratings if r.get("value", 0) > 0 and r.get("scores")]
    disliked = [r for r in ratings if r.get("value", 0) < 0 and r.get("scores")]
    out = {"tricks": len(tricks), "practised": sum(t.practised for t in tricks), "worked": sum(t.worked for t in tricks),
           "likes": len(liked), "dislikes": len(disliked), "findings": []}
    if len(liked) + len(disliked) < 12 or not liked or not disliked:
        out["findings"].append(f"Not enough yet to say anything about your taste: {len(liked) + len(disliked)} ratings so far. Around 12, with some of each, is the minimum.")
        return out
    for key, label in (("novelty", "unexpected pairings"), ("difficulty", "harder transitions"), ("compatibility", "close musical fits")):
        up = sum(r["scores"][key] for r in liked) / len(liked)
        down = sum(r["scores"][key] for r in disliked) / len(disliked)
        if abs(up - down) >= 10:
            out["findings"].append(f"You tend to {'like' if up > down else 'reject'} {label} (liked ones average {up:.0f}, rejected ones {down:.0f}).")
    by_diff = {}
    for t in tricks:
        if t.practised:
            p, w = by_diff.get(t.difficulty, (0, 0))
            by_diff[t.difficulty] = (p + t.practised, w + t.worked)
    for d, (p, w) in by_diff.items():
        if p >= 5:
            out["findings"].append(f"{d.capitalize()} tricks: {w} of {p} practice runs worked.")
    if not out["findings"]:
        out["findings"].append("No clear pattern in your ratings yet. That is a real result, not a failure.")
    return out
