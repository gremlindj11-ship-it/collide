"""Suggest a running order for a playlist using DJ mixing rules.

Rules, in rough order of weight:
  1. Tempo: neighbours within ~3% are free, 6% is the usual pitch-fader limit,
     more than that needs a cut. Half/double time (87 <-> 174) counts as close.
  2. Harmonic mixing on the Camelot wheel: same key, +/-1, or relative
     major/minor blend cleanly; +2 and +7 are "energy boost" moves; the rest clash.
  3. Energy: small steps between neighbours, no cliff edges.
  4. Variety: avoid the same artist twice in a row; keep related genres together.
  5. Shape: the whole set follows an arc (warm up -> peak -> ease off).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .core import Track, norm

WEIGHTS = {"tempo": 1.0, "key": 0.7, "energy": 0.5, "artist": 0.6, "genre": 0.35}

# Experience levels: which transition difficulties each level is shown.
# FLOW: straightforward mixing. BLEND: intermediate. COLLISION: advanced and unconventional.
# CHAOS: everything, ranked for novelty first. Not tiers; change whenever you like.
LEVELS = {"flow": {"easy"}, "blend": {"easy", "medium"}, "collision": {"easy", "medium", "hard"}, "chaos": {"easy", "medium", "hard"}}


@dataclass
class Equipment:
    """What you actually play on, so advice never asks for something your kit cannot do."""

    name: str = ""
    decks: int = 2
    tempo_range: int = 8  # how far the tempo fader moves, in percent
    echo: bool = True  # an echo/delay effect to exit a track with
    loops: bool = True
    stems: bool = False
    key_shift: bool = False

    @classmethod
    def from_dict(cls, d: dict | None) -> "Equipment":
        e = cls()
        for k, v in (d or {}).items():
            if hasattr(e, k):
                setattr(e, k, type(getattr(e, k))(v))
        e.decks = max(1, min(e.decks, 4))
        e.tempo_range = max(4, min(e.tempo_range, 100))
        return e

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_KIT = Equipment()

# Your own verdicts on pairs: {frozenset({id_a, id_b}): +1 or -1}. Loaded from ratings.jsonl.
FEEDBACK: dict[frozenset, int] = {}


def tempo_gap(a: float, b: float) -> tuple[float, bool]:
    """Smallest % tempo difference, allowing half/double time. Returns (gap, used_half_time)."""
    if not a or not b:
        return 0.0, False
    gaps = [(abs(b * m / a - 1), m != 1) for m in (1, 0.5, 2)]
    return min(gaps)


def key_penalty(a: str, b: str) -> tuple[float, str]:
    if not a or not b:
        return 0.3, "key unknown"
    na, la, nb, lb = int(a[:-1]), a[-1], int(b[:-1]), b[-1]
    step = (nb - na) % 12
    if a == b:
        return 0.0, "same key"
    if la == lb and step in (1, 11):
        return 0.1, "adjacent key"
    if na == nb:
        return 0.15, "relative major/minor"
    if la == lb and step in (2, 7):
        return 0.45, "energy-boost key change"
    if la != lb and step in (1, 11):
        return 0.5, "diagonal key move"
    return 1.0, "key clash"


def transition(a: Track, b: Track) -> tuple[float, str]:
    """Cost of mixing a -> b (0 = seamless) and a plain-English note."""
    gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
    tempo = min((gap / 0.06) ** 2, 6.0) + (0.3 if half else 0.0)
    kp, kname = key_penalty(a.camelot, b.camelot)
    if gap > 0.08:
        kp *= 0.3  # no long blend possible, so key matters much less
    energy = abs(b.energy - a.energy) * 2
    artist = 1.0 if {norm(x) for x in a.artists} & {norm(x) for x in b.artists} else 0.0
    ga, gb = set(a.genres), set(b.genres)
    genre = 1 - len(ga & gb) / len(ga | gb) if ga and gb else 0.5
    cost = (
        WEIGHTS["tempo"] * tempo
        + WEIGHTS["key"] * kp
        + WEIGHTS["energy"] * energy
        + WEIGHTS["artist"] * artist
        + WEIGHTS["genre"] * genre
    )
    verdict = FEEDBACK.get(frozenset((a.id, b.id)))
    if verdict:
        cost = max(cost - 0.8, 0.0) if verdict > 0 else cost + 3.0
    bits = []
    if gap > 0.08:
        bits.append(f"tempo jump {gap * 100:.0f}% - cut or echo out")
    elif gap > 0.03:
        bits.append(f"tempo {gap * 100:.0f}% apart")
    if half:
        bits.append("half/double-time switch")
    if gap <= 0.08:
        bits.append(f"{a.camelot or '?'} > {b.camelot or '?'} {kname}")
    if artist:
        bits.append("same artist")
    return cost, ", ".join(bits)


def difficulty(a: Track, b: Track) -> str:
    """How hard is this blend to pull off? easy / medium / hard."""
    gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
    kp, _ = key_penalty(a.camelot, b.camelot)
    if gap <= 0.03 and kp <= 0.15 and not half:
        return "easy"
    if gap <= 0.06 and kp <= 0.5:
        return "medium"
    return "hard"


def explain(a: Track, b: Track, kit: Equipment = DEFAULT_KIT) -> str:
    """The same transition advice as transition(), in plain words, limited to what your kit can do."""
    gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
    kp, _ = key_penalty(a.camelot, b.camelot)
    exit_move = "echo out" if kit.echo else "let it finish on a breakdown"
    if gap > 0.08:
        return f"Too far apart in speed to blend. Cut on the first beat of a bar, or {exit_move}."
    if gap * 100 > kit.tempo_range:
        return f"Needs a {gap * 100:.0f}% tempo change and your fader moves {kit.tempo_range}%. Cut on the first beat of a bar, or {exit_move}."
    if gap <= 0.01:
        speed = "Same speed"
    elif gap <= 0.03:
        speed = "Nearly the same speed"
    elif gap <= 0.06:
        speed = f"Nudge the tempo about {gap * 100:.0f}%"
    else:
        speed = f"Big tempo push ({gap * 100:.0f}%), so keep the blend short"
    if kp == 0:
        keys = "the keys match, so a long blend works"
    elif kp <= 0.15:
        keys = "the keys sit well together"
    elif kp <= 0.5:
        keys = "the key change lifts the energy, so swap fairly quickly"
    else:
        keys = "the keys clash, so mix over drums only and keep melodies apart" + (" (or use key shift)" if kit.key_shift else "")
    lead = "Half-time trick: one is double the speed of the other, so the beats still line up. " if half else ""
    verdict = FEEDBACK.get(frozenset((a.id, b.id)))
    tail = " You liked this one." if verdict and verdict > 0 else ""
    return f"{lead}{speed}; {keys}.{tail}"


SOURCE_WORDS = {"spotify": "Spotify's guess", "rekordbox": "rekordbox", "audio": "COLLIDE's own listen"}


def track_confidence(t: Track) -> tuple[float, float]:
    """(tempo, key) trust, 0-1. Spotify's numbers: 0.5 (0.35 if the tempo had to be doubled on a
    guess). rekordbox: 0.8. COLLIDE's own analysis: 0.45 to 0.85 depending on how clear the audio
    was. Capped below 1 because the analysis has only been benchmarked on generated audio so far."""
    def one(source, conf, guessed=False):
        if source == "rekordbox":
            return 0.8
        if source == "audio":
            return 0.45 + 0.4 * max(0.0, min(conf, 1.0))
        return 0.35 if guessed else 0.5

    tempo = one(t.bpm_source, t.bpm_conf, t.bpm_source == "spotify" and t.bpm_eff != t.bpm)
    key = one(t.key_source, t.key_conf) if t.camelot else 0.2
    return tempo, key


def pair_confidence(a: Track, b: Track) -> tuple[int, str]:
    vals = [*track_confidence(a), *track_confidence(b)]
    tempo_src = sorted({SOURCE_WORDS[a.bpm_source], SOURCE_WORDS[b.bpm_source]})
    key_src = sorted({SOURCE_WORDS[a.key_source], SOURCE_WORDS[b.key_source]})
    note = f"Tempo from {' and '.join(tempo_src)}; key from {' and '.join(key_src)}."
    if not a.camelot or not b.camelot:
        note += " A key is missing."
    if not a.genres or not b.genres:
        note += " No genre tags for one track, so novelty is partly a guess."
    return round(100 * min(vals)), note


def guide_steps(a: Track, b: Track, kit: Equipment = DEFAULT_KIT) -> list[str]:
    """A beginner-friendly, numbered way to try a transition that is above the easy level."""
    gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
    kp, _ = key_penalty(a.camelot, b.camelot)
    faster = b.bpm_eff * (0.5 if half and b.bpm_eff > a.bpm_eff * 1.5 else 2 if half and b.bpm_eff < a.bpm_eff / 1.5 else 1) > a.bpm_eff
    steps = []
    if gap > 0.08 or gap * 100 > kit.tempo_range:
        steps = ["These two are too far apart in speed to blend, so this is a cut, not a mix.",
                 "Let the track that is playing reach the end of a phrase (count 8 bars).",
                 ("Turn on the echo effect on the last beat, then close its fader." if kit.echo else "On the last beat of the phrase, close its fader."),
                 "Start the new track on its first beat at full volume, exactly where the next bar would have begun."]
        return steps
    if half:
        steps.append("Half-time trick: one track counts twice as fast as the other, so every second beat lines up. Tap your foot to the slower one.")
    if gap > 0.03:
        steps.append(f"Before you bring it in, move the new track's tempo {'down' if faster else 'up'} by about {gap * 100:.0f}% so the beats stop drifting.")
    else:
        steps.append("The speeds already nearly match, so only tiny nudges are needed.")
    steps.append("Start the new track on the first beat of a phrase with its bass turned all the way down.")
    if kp > 0.5:
        steps.append("The keys clash, so keep this short: swap the bass over after 8 bars and take the old track out within 16." + (" Or use key shift to bring them together first." if kit.key_shift else ""))
    elif kp > 0.15:
        steps.append("The key changes here, which lifts the energy. Swap the bass over after 8 bars, then fade the old track out.")
    else:
        steps.append("The keys agree, so take your time: swap the bass over after 16 bars, then ease the old track out.")
    steps.append("Record yourself trying it, then give it a thumbs up or down here so COLLIDE learns what works for you.")
    return steps


def scores(a: Track, b: Track) -> dict:
    """Four separate 0-100 readings for a transition. Deliberately never combined into one number.

    compatibility: how well the two tracks fit musically (tempo, key, energy).
    difficulty:    how hard the blend is to execute.
    novelty:       how unexpected the pairing is (genre, era, label).
    confidence:    how far to trust the numbers above, from where each track's tempo and key
                   came from (see track_confidence).
    """
    gap, half = tempo_gap(a.bpm_eff, b.bpm_eff)
    kp, _ = key_penalty(a.camelot, b.camelot)
    de = abs(b.energy - a.energy)
    compat = 100 * (1 - min(1.0, 0.5 * min(gap / 0.08, 1) + 0.35 * kp + 0.15 * min(de * 2, 1)))
    diff = min(100.0, min(gap / 0.08, 1) * 50 + (20 if half else 0) + kp * 20 + min(de, 0.5) * 20)
    ga, gb = set(a.genres), set(b.genres)
    genre_far = 1 - len(ga & gb) / len(ga | gb) if ga and gb else 0.5
    try:
        years = abs(int(a.released[:4]) - int(b.released[:4]))
    except ValueError:
        years = 0
    other_label = bool(a.label and b.label and a.label != b.label)
    novelty = genre_far * 55 + min(years, 40) / 40 * 30 + (15 if other_label else 0)
    conf, why = pair_confidence(a, b)
    return {
        "compatibility": round(compat), "difficulty": round(diff), "novelty": round(novelty),
        "confidence": conf, "confidence_note": why,
    }


def _intensity(tracks: list[Track]) -> list[float]:
    def z(vals):
        mean = sum(vals) / len(vals)
        sd = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5 or 1.0
        return [(v - mean) / sd for v in vals]

    return [0.6 * b + 0.4 * e for b, e in zip(z([t.bpm_eff for t in tracks]), z([t.energy for t in tracks]))]


def total_cost(order: list[Track]) -> float:
    return sum(transition(a, b)[0] for a, b in zip(order, order[1:]))


def suggest_order(tracks: list[Track], arc: str = "peak", window: int = 8) -> list[Track]:
    """arc: 'peak' (build, peak at ~75%, ease off), 'rise' (build all the way) or 'keep'
    (stay near the playlist's current order and only smooth neighbours)."""
    if len(tracks) < 3:
        return list(tracks)
    if arc == "keep":
        order = list(tracks)
    else:
        inten = _intensity(tracks)
        asc = [t for _, _, t in sorted(zip(inten, range(len(tracks)), tracks), key=lambda x: (x[0], x[1]))]
        if arc == "peak":
            down = asc[3::4]  # every 4th track is saved for the wind-down
            keep = set(map(id, down))
            order = [t for t in asc if id(t) not in keep] + down[::-1]
        else:
            order = asc
    home = {id(t): i for i, t in enumerate(order)}  # each track stays within `window` of its arc slot

    def local(o, i):
        c = 0.0
        if i > 0:
            c += transition(o[i - 1], o[i])[0]
        if i < len(o) - 1:
            c += transition(o[i], o[i + 1])[0]
        return c

    for _ in range(40):
        improved = False
        for i in range(len(order) - 1):
            for j in range(i + 1, min(i + window + 1, len(order))):
                if abs(home[id(order[j])] - i) > window or abs(home[id(order[i])] - j) > window:
                    continue
                before = local(order, i) + local(order, j)
                order[i], order[j] = order[j], order[i]
                after = local(order, i) + local(order, j)
                if after < before - 1e-9:
                    improved = True
                else:
                    order[i], order[j] = order[j], order[i]
        if not improved:
            break
    return order


def order_rows(order: list[Track]) -> list[dict]:
    rows = []
    for i, t in enumerate(order):
        note = transition(order[i - 1], t)[1] if i else "opener"
        rows.append(
            {
                "#": i + 1,
                "Artist(s)": t.artist,
                "Title": t.title,
                "Version": t.version or "Original",
                "BPM": round(t.bpm_eff) if t.bpm_eff else "",
                "Key": t.camelot,
                "Energy": round(t.energy * 10, 1),
                "Mix in from previous": note,
            }
        )
    return rows

