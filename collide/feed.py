"""The discovery feed: things worth knowing that COLLIDE found in YOUR library.

Every item comes from something measured (your audio, your files, your ratings). Nothing here is a
generic recommendation, and nothing is shown until there is real analysis to base it on.
"""
from __future__ import annotations

import numpy as np

from .library import Library
from .setorder import difficulty, key_penalty, tempo_gap


def sound_map(lib: Library) -> dict[str, tuple[float, float]]:
    """2-D positions where nearby means 'sounds alike' (PCA of the sound fingerprints)."""
    have = [t for t in lib.tracks if t.feat]
    if len(have) < 5:
        return {}
    x = np.array([t.feat for t in have], dtype=np.float64)
    x = (x - x.mean(axis=0)) / (x.std(axis=0) + 1e-9)
    _, _, vt = np.linalg.svd(x, full_matrices=False)
    xy = x @ vt[:2].T
    xy = xy / (np.abs(xy).max(axis=0) + 1e-9) * 0.95
    return {t.id: (round(float(a), 4), round(float(b), 4)) for t, (a, b) in zip(have, xy)}


def sound_neighbours(lib: Library, k: int = 3) -> dict[str, list[tuple[str, float]]]:
    have = [t for t in lib.tracks if t.feat]
    if len(have) < 5:
        return {}
    x = np.array([t.feat for t in have], dtype=np.float64)
    x = (x - x.mean(axis=0)) / (x.std(axis=0) + 1e-9)
    d = np.linalg.norm(x[:, None, :] - x[None, :, :], axis=2)
    np.fill_diagonal(d, np.inf)
    typical = float(np.median(d[np.isfinite(d)]))
    out = {}
    for i, t in enumerate(have):
        order = np.argsort(d[i])[:k]
        out[t.id] = [(have[j].id, round(float(d[i, j] / typical), 3)) for j in order]
    return out


def build(lib: Library) -> list[dict]:
    by_id = {t.id: t for t in lib.tracks}
    heard = [t for t in lib.tracks if t.bpm_source == "audio" or t.feat]
    items: list[dict] = []
    if len(heard) < 3:
        return items

    def item(kind, title, body, tracks=(), action=""):
        items.append({"kind": kind, "title": title, "body": body, "tracks": list(tracks), "action": action})

    # 1. where the audio contradicts Spotify's numbers
    for t in lib.tracks:
        was = t.was.get("spotify_bpm")
        mine = t.was.get("collide_bpm", t.bpm if t.bpm_source == "audio" else 0)
        if was and mine:
            gap, half = tempo_gap(was, mine)
            if gap > 0.04:
                item("correction", f"Spotify had the tempo wrong on {t.title}", f"Spotify says {was:.0f} BPM. Your file plays at {mine:.0f}. Every suggestion for this track now uses the real tempo.", [t.id])
            elif half:
                item("correction", f"{t.title} is {mine:.0f}, not {was:.0f}", f"Spotify counted it at half or double speed. COLLIDE reports tempos between 88 and 176 and treats the other octave as mixable.", [t.id])
    items[:] = items[:6]

    # 2. where COLLIDE's listen and rekordbox disagree (worth a check by ear)
    odd = [d for d in lib.disagreements if (d["what"] == "bpm" and not any(abs(d["collide"] / (d["rekordbox"] * m) - 1) <= 0.02 for m in (0.5, 1, 2)))
           or (d["what"] == "key" and key_penalty(d["collide"], d["rekordbox"])[0] > 0.15)]
    for d in odd[:4]:
        t = by_id[d["id"]]
        what = f"{d['collide']:.0f} BPM here, {d['rekordbox']:.0f} in rekordbox" if d["what"] == "bpm" else f"{d['collide']} here, {d['rekordbox']} in rekordbox"
        item("check", f"Two opinions on {t.title}", f"COLLIDE and rekordbox disagree on the {'tempo' if d['what'] == 'bpm' else 'key'}: {what}. rekordbox's value is being used; worth checking by ear.", [t.id])

    # 3. sound-alikes from different worlds that will also blend
    near = sound_neighbours(lib)
    seen_pairs, twins = set(), []
    for tid, others in near.items():
        a = by_id[tid]
        for oid, dist in others:
            b = by_id[oid]
            pair = frozenset((tid, oid))
            if pair in seen_pairs or dist > 0.55:
                continue
            seen_pairs.add(pair)
            different = bool(a.artists and b.artists and a.artists[0] != b.artists[0])
            if different and a.bpm_eff and b.bpm_eff and difficulty(a, b) != "hard":
                twins.append((dist, a, b))
    for dist, a, b in sorted(twins, key=lambda x: x[0])[:5]:
        worlds = f" ({', '.join(a.genres[:1])} and {', '.join(b.genres[:1])})" if a.genres and b.genres and not set(a.genres) & set(b.genres) else ""
        item("twins", f"{a.title} and {b.title} sound alike", f"Different artists{worlds}, similar sound, and they should blend ({difficulty(a, b)}). Based on an early sound fingerprint, so audition before trusting.", [a.id, b.id], "trick")

    # 4. glue tracks and loners, from analysed tempo and key
    sure = [t for t in lib.tracks if t.bpm_source != "spotify" and t.camelot]
    if len(sure) >= 8:
        easy = {t.id: [o for o in sure if o is not t and difficulty(t, o) == "easy"] for t in sure}
        hub = max(sure, key=lambda t: len(easy[t.id]))
        if len(easy[hub.id]) >= 4:
            item("glue", f"{hub.title} goes with almost anything", f"It blends easily into {len(easy[hub.id])} of your analysed tracks. A good one to reach for when you are stuck.", [hub.id])
        loners = [t for t in sure if not easy[t.id]]
        if loners:
            names = ", ".join(t.title for t in loners[:3]) + (f" and {len(loners) - 3} more" if len(loners) > 3 else "")
            item("loner", f"{len(loners)} tracks have no easy way in", f"{names}. Nothing in your analysed library blends into them easily. Try Wormhole to find a route, or Plot twist to make an entrance.", [t.id for t in loners[:3]], "wormhole")

    # 5. where COLLIDE is unsure of its own listening
    unsure = [t for t in lib.tracks if t.bpm_source == "audio" and t.bpm_conf < 0.3] + [t for t in lib.tracks if t.key_source == "audio" and t.key_conf < 0.15]
    unsure = list({t.id: t for t in unsure}.values())
    if unsure:
        names = ", ".join(t.title for t in unsure[:4]) + (f" and {len(unsure) - 4} more" if len(unsure) > 4 else "")
        item("unsure", f"COLLIDE is not sure about {len(unsure)} tracks", f"{names}. The beat or key was not clear enough to be confident (beatless intros, live drummers and unusual tunings cause this). Their suggestions carry a low confidence reading.", [t.id for t in unsure[:4]])

    # 5b. music you own that is on none of your playlists, with what it would sit next to
    listed = {tid for tid, names in lib.membership.items() if names}
    in_sets = [t for t in lib.tracks if t.id in listed and t.file and t.bpm_eff and t.camelot]
    shelf = []
    for t in lib.tracks:
        if t.id in listed or not t.file or not t.bpm_eff or not t.camelot:
            continue
        mates = [o for o in in_sets if difficulty(t, o) == "easy" and not (set(t.artists) & set(o.artists))]
        if mates:
            shelf.append((len(mates), t, mates))
    for n, t, mates in sorted(shelf, key=lambda x: -x[0])[:5]:
        names = ", ".join(m.title for m in mates[:3])
        item("overlooked", f"{t.title} is in your library but on no playlist", f"{t.artist or 'Unknown artist'}. It should blend easily with {names}"
             f"{f' and {n - 3} more' if n > 3 else ''} from your playlists. Tempo and key decide this, not taste: audition it.", [t.id] + [m.id for m in mates[:2]])

    # 6. quality problems found in your files
    bad = [(by_id[i], fix) for i, (state, fix) in lib.status.items() if i in by_id and state == "Found, but check quality"]
    for t, fix in bad[:3]:
        item("quality", f"Check the file for {t.title}", fix, [t.id])
    return items
