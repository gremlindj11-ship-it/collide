"""Playlist ingestion, library scanning and track matching."""
from __future__ import annotations

import csv
import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

AUDIO_EXT = {".mp3", ".flac", ".wav", ".aiff", ".aif", ".m4a", ".aac", ".ogg", ".opus"}
LOSSLESS = {"flac", "wav", "aiff", "alac"}

_VERSION_RE = re.compile(
    r"\b(original|remix|rmx|mixx?|mixed|edit|version|versão|versao|rework|reshape|dub|vip|bootleg|flip|refix|"
    r"remaster(ed)?|instrumental|extended|radio|demo|cut)\b",
    re.I,
)
_ORIGINAL = {"", "original", "original mix", "original version", "album version"}
_CAM_MAJOR = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1]
_CAM_MINOR = [5, 12, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10]
_HALF_TIME_GENRES = re.compile(r"drum and bass|jungle|footwork|liquid funk|drumstep|breakcore|juke", re.I)


def norm(s: str) -> str:
    """Lower-case, accent-free, punctuation-free form used for comparing names."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = s.replace("&", " and ")
    s = re.sub(r"[\(\[]?\b(feat|ft|featuring)\b\.?[^\)\]]*[\)\]]?", " ", s)
    s = re.sub(r"[^\w]+|_", " ", s)
    return " ".join(s.split())


def norm_all(s: str) -> str:
    """Like norm(), but keeps the names after 'feat.' instead of dropping them. Used for search text,
    where norm() on a joined string would throw away everything that follows the word 'feat'."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold().replace("&", " and ")
    s = re.sub(r"\b(feat|ft|featuring)\b\.?", " ", s)
    s = re.sub(r"[^\w]+|_", " ", s)
    return " ".join(s.split())


def split_version(name: str) -> tuple[str, str]:
    """'Title - X Remix' / 'Title (X Remix)' -> ('Title', 'X Remix')."""
    t = (name or "").strip()
    version = ""
    if " - " in t:
        base, tail = t.rsplit(" - ", 1)
        if _VERSION_RE.search(tail):
            t, version = base.strip(), tail.strip()
        elif re.match(r"(feat|ft)\b", tail, re.I):
            t = base.strip()
    if not version:
        m = re.search(r"\s*[\(\[]([^\(\)\[\]]*)[\)\]]\s*$", t)
        if m and _VERSION_RE.search(m.group(1)):
            t, version = t[: m.start()].strip(), m.group(1).strip()
    return t, version


def version_key(v: str) -> str:
    n = norm(v)
    return "" if n in _ORIGINAL else n


def mmss(seconds: float) -> str:
    s = round(seconds or 0)
    return f"{s // 60}:{s % 60:02d}"


# ---------------------------------------------------------------- playlists


@dataclass
class Track:
    id: str
    name: str
    title: str
    version: str
    artists: list[str]
    isrc: str = ""
    album: str = ""
    label: str = ""
    released: str = ""
    duration: float = 0.0
    bpm: float = 0.0
    camelot: str = ""
    energy: float = 0.0
    genres: list[str] = field(default_factory=list)
    file: str = ""  # the audio file for this track, once linked
    bpm_source: str = "spotify"  # "spotify", "rekordbox" or "audio" (COLLIDE's own analysis)
    key_source: str = "spotify"
    bpm_conf: float = 0.0  # 0-1, only meaningful when the source is "audio"
    key_conf: float = 0.0
    bpm_alt: float = 0.0  # the other plausible tempo octave
    was: dict = field(default_factory=dict)  # earlier values that were replaced, e.g. {"spotify_bpm": 110.0}
    feat: list[float] = field(default_factory=list)  # sound fingerprint

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)

    @property
    def display(self) -> str:
        v = f" ({self.version})" if self.version else ""
        return f"{self.artist} - {self.title}{v}"

    @property
    def dj_mix_cut(self) -> bool:
        return norm(self.version) == "mixed"

    @property
    def bpm_eff(self) -> float:
        """Spotify reports some 160-180 BPM genres at half speed; undo that (only for Spotify's numbers)."""
        if self.bpm_source != "spotify":
            return self.bpm
        if self.bpm and self.bpm < 100 and _HALF_TIME_GENRES.search(",".join(self.genres)):
            return self.bpm * 2
        return self.bpm


def _float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _camelot(key, mode) -> str:
    try:
        k, m = int(key), int(mode)
    except (TypeError, ValueError):
        return ""
    if not 0 <= k <= 11:
        return ""
    return f"{_CAM_MAJOR[k]}B" if m == 1 else f"{_CAM_MINOR[k]}A"


def playlist_name(path: Path) -> str:
    stem = re.sub(r"^[0-9a-f]{8}-", "", Path(path).stem)
    return stem.replace("_", " ").strip() or "playlist"


def load_playlist(path: Path) -> tuple[str, list[Track]]:
    """Read an Exportify CSV (exportify.net) into an ordered list of tracks."""
    tracks: list[Track] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            name = (r.get("Track Name") or "").strip()
            if not name:
                continue
            title, version = split_version(name)
            isrc = (r.get("ISRC") or "").strip().upper()
            tracks.append(
                Track(
                    id=isrc or (r.get("Track URI") or name).strip(),
                    name=name,
                    title=title,
                    version=version,
                    artists=[a.strip() for a in (r.get("Artist Name(s)") or "").split(";") if a.strip()],
                    isrc=isrc,
                    album=(r.get("Album Name") or "").strip(),
                    label=(r.get("Record Label") or "").strip(),
                    released=(r.get("Release Date") or "").strip(),
                    duration=_float(r.get("Duration (ms)")) / 1000,
                    bpm=_float(r.get("Tempo")),
                    camelot=_camelot(r.get("Key"), r.get("Mode")),
                    energy=_float(r.get("Energy")),
                    genres=[g.strip() for g in (r.get("Genres") or "").split(",") if g.strip()],
                )
            )
    return playlist_name(path), tracks


def unique(tracks: list[Track]) -> list[Track]:
    """The same tracks in the same order, each once."""
    return list({t.id: t for t in tracks}.values())


def find_playlists(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        out += sorted(p.glob("*.csv")) if p.is_dir() else [p]
    return out


def load_collection(paths: list[str]):
    """All playlists, the unique tracks across them, and which playlists each track is in."""
    playlists = [load_playlist(p) for p in find_playlists(paths)]
    unique: dict[str, Track] = {}
    membership: dict[str, list[str]] = {}
    for name, tracks in playlists:
        for t in tracks:
            unique.setdefault(t.id, t)
            if name not in membership.setdefault(t.id, []):
                membership[t.id].append(name)
    return playlists, list(unique.values()), membership


def find_track(tracks: list[Track], query: str) -> Track | None:
    """Pick the track whose 'artist title version' best contains the query words."""
    words = norm(query).split()
    best, best_hits = None, 0
    for t in tracks:
        hay = f" {norm(t.display)} "
        hits = sum(f" {w} " in hay for w in words)
        if hits > best_hits:
            best, best_hits = t, hits
    return best if words and best_hits >= max(1, (len(words) + 1) // 2) else None


# ------------------------------------------------------------------ library


@dataclass
class AudioFile:
    path: str
    size: int = 0
    mtime: int = 0
    artist: str = ""
    title: str = ""
    version: str = ""
    album: str = ""
    isrc: str = ""
    fn_artist: str = ""
    fn_title: str = ""
    fn_version: str = ""
    duration: float = 0.0
    bitrate: int = 0  # kbps
    sample_rate: int = 0
    codec: str = ""
    error: str = ""
    bitrate_mode: str = ""  # "cbr", "vbr", "abr" or "" when the file does not say (MP3 only)
    encoder: str = ""       # e.g. "LAME 3.100 -V 0", when the file records it

    @property
    def lossless(self) -> bool:
        return self.codec in LOSSLESS

    @property
    def best_version(self) -> str:
        return self.version or self.fn_version

    @property
    def haystack(self) -> str:
        # each part on its own: joined first, a 'feat.' in the artist used to erase the title (0.6 bug)
        return " ".join(filter(None, (norm_all(x) for x in (self.artist, self.title, self.version, Path(self.path).stem))))


def _codec(m, path: Path) -> str:
    kind = type(m).__name__.lower()
    if "mp3" in kind:
        return "mp3"
    if "flac" in kind:
        return "flac"
    if "wave" in kind:
        return "wav"
    if "aiff" in kind:
        return "aiff"
    if "mp4" in kind:
        return "alac" if str(getattr(m.info, "codec", "")).startswith("alac") else "aac"
    if "opus" in kind:
        return "opus"
    if "vorbis" in kind:
        return "vorbis"
    return path.suffix.lstrip(".").lower()


def read_audio(path: Path) -> AudioFile:
    st = path.stat()
    f = AudioFile(path=str(path), size=st.st_size, mtime=st.st_mtime_ns)
    stem = re.sub(r"^\s*\d{1,3}\s*[\.\-_\)]\s*", "", path.stem)
    if " " not in stem:
        stem = stem.replace("_", " ")
    parts = [p.strip() for p in stem.split(" - ") if p.strip()]
    if len(parts) >= 2:
        f.fn_artist, fn_title = parts[0], " - ".join(parts[1:])
    else:
        fn_title = stem
    f.fn_title, f.fn_version = split_version(fn_title)
    try:
        import mutagen

        m = mutagen.File(str(path), easy=True)
        if m is None:
            f.error = "not recognised as audio"
            return f
        f.duration = float(getattr(m.info, "length", 0) or 0)
        f.sample_rate = int(getattr(m.info, "sample_rate", 0) or 0)
        br = getattr(m.info, "bitrate", 0) or (st.st_size * 8 / f.duration if f.duration else 0)
        f.bitrate = round(br / 1000)
        f.codec = _codec(m, path)
        if f.codec == "mp3":
            mode = str(getattr(m.info, "bitrate_mode", "")).rsplit(".", 1)[-1].lower()
            f.bitrate_mode = mode if mode in ("cbr", "vbr", "abr") else ""
            f.encoder = " ".join(x for x in (str(getattr(m.info, "encoder_info", "") or ""), str(getattr(m.info, "encoder_settings", "") or "")) if x)[:60]
        tags = m.tags

        def tag(easy: str, id3: str) -> str:
            if tags is None:
                return ""
            try:
                v = tags.get(easy)
                if v:
                    return str(v[0]).strip()
            except Exception:
                pass
            try:  # WAV / AIFF carry raw ID3 frames
                v = tags.getall(id3)
                return str(v[0]).strip() if v else ""
            except Exception:
                return ""

        f.artist = tag("artist", "TPE1")
        f.album = tag("album", "TALB")
        f.isrc = tag("isrc", "TSRC").replace("-", "").upper()
        f.title, f.version = split_version(tag("title", "TIT2"))
    except Exception as e:  # corrupt header etc.
        f.error = f"unreadable ({type(e).__name__})"
    return f


SCAN_VERSION = 4  # bump when what read_audio() extracts changes, so old entries are re-read


def file_identity(path) -> tuple[int, int] | None:
    """(size, modified time in nanoseconds), or None if the file is gone."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


class Cache:
    """Remembers scan results so re-runs only look at new files. A damaged or outdated cache is
    discarded rather than trusted: everything in it can be rebuilt from the files."""

    def __init__(self, path: Path | None):
        self.path = path
        self.data: dict = {"version": SCAN_VERSION, "scan": {}}
        if path and path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("version") == SCAN_VERSION and isinstance(loaded.get("scan"), dict):
                    self.data = loaded
            except Exception:
                pass

    @staticmethod
    def key(path, size, mtime_ns) -> str:
        return f"{path}|{size}|{mtime_ns}"

    def save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            os.replace(tmp, self.path)


def scan_library(root: Path, cache: Cache, skip: Path | None = None, progress=None) -> list[AudioFile]:
    files: list[AudioFile] = []
    paths = []
    for dirpath, dirnames, filenames in os.walk(root):
        if skip and Path(dirpath).resolve() == skip.resolve():
            dirnames[:] = []
            continue
        paths += [Path(dirpath) / n for n in filenames if Path(n).suffix.lower() in AUDIO_EXT]
    scans = cache.data.setdefault("scan", {})
    for i, p in enumerate(sorted(paths), 1):
        try:
            st = p.stat()
        except OSError:
            continue
        k = Cache.key(p, st.st_size, st.st_mtime_ns)
        f = None
        if k in scans:
            try:
                f = AudioFile(**scans[k])
            except TypeError:  # entry from another version or damaged
                f = None
        if f is None:
            f = read_audio(p)
            scans[k] = asdict(f)
        files.append(f)
        if progress and i % 50 == 0:
            progress(f"  scanned {i}/{len(paths)} files")
    return files


# ----------------------------------------------------------------- matching


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _sequel(title: str) -> str:
    """A number at the END of a title ('night drive 2' -> '2'). Leading track numbers are ignored."""
    words = title.split()
    return words[-1] if len(words) > 1 and words[-1].isdigit() else ""


def loose_overlap(track: Track, f: AudioFile) -> tuple[float, int]:
    """How many of the requested track's words appear anywhere in the file's names, for badly tagged files
    (artist and title swapped, title in the version field ...). Returns (share of wanted words found, count)."""
    want = set(norm_all(f"{track.artist} {track.title}").split()) - _FILLER
    have = set(f.haystack.split())
    close = lambda w: w in have or (len(w) > 4 and any(abs(len(w) - len(h)) <= 1 and _sim(w, h) >= 0.84 for h in have))
    found = sum(1 for w in want if close(w))
    return (found / len(want) if want else 0.0), found


_FILLER = {"the", "a", "and", "of", "mix", "remix", "edit", "version", "original", "feat", "ft"}


def match_score(track: Track, f: AudioFile) -> float:
    if track.isrc and f.isrc and track.isrc == f.isrc:
        return 1.0
    want_titles = {norm(track.title), norm(track.title.split(" - ")[0])} - {""}
    hay = f" {f.haystack} "
    artist_hit = any(f" {k} " in hay for k in map(norm, track.artists) if k)
    best = 0.0
    for fa, ft in ((f.artist, f.title), (f.fn_artist, f.fn_title)):
        if not ft:
            continue
        ts = max((_sim(w, norm(ft)) for w in want_titles), default=0.0)
        if ts < 0.75:
            continue
        if _sequel(norm(track.title)) != _sequel(norm(ft)):
            continue  # 'Song' and 'Song 2' are different tracks however alike the names look
        a = 1.0 if artist_hit else _sim(norm(track.artists[0]) if track.artists else "", norm(fa))
        best = max(best, 0.65 * ts + 0.35 * a)
    return best


_GENERIC = {"extended", "extended mix", "extended version", "club mix", "full length", "12 inch", "12 inch mix"}
_SHORT = {"edit", "radio edit", "radio mix", "radio version", "short edit", "single edit"}


def version_family(v: str) -> str:
    """'' for the original, 'extended'/'short' for generic length variants, else the named version itself."""
    k = version_key(v)
    k = re.sub(r"\b(remaster(ed)?( \d{4})?|\d{4} remaster(ed)?)\b", "", k).strip()
    if k in _ORIGINAL:
        return ""
    if k in _GENERIC:
        return "extended"
    if k in _SHORT:
        return "short"
    return k


def assess_version(track: Track, f: AudioFile) -> tuple[bool, list[str]]:
    """Is this file the same version/edit the playlist asks for?

    A matching length can excuse a missing or generic label ("Original Mix" vs nothing), but never
    two different NAMED versions: two remixes of the same track are often the same length.
    A matching ISRC settles it, because an ISRC identifies one specific recording.
    """
    lengths = f"file {mmss(f.duration)} vs playlist {mmss(track.duration)}"
    if track.isrc and f.isrc and track.isrc == f.isrc:
        return True, ["same ISRC as the playlist track"]
    tv, fv = version_family(track.version), version_family(f.best_version)
    dd = abs(f.duration - track.duration) if f.duration and track.duration else None
    want, got = track.version or "Original", f.best_version or "Original"
    if tv == fv:
        if dd is not None and dd > 15:
            return False, [f"different length ({lengths}) - probably a different edit"]
        return True, ([f"length differs by {dd:.0f}s ({lengths})"] if dd is not None and dd > 5 else [])
    named = lambda fam: fam not in ("", "extended", "short")
    if named(tv) or named(fv):
        if named(tv) and named(fv):
            return False, [f"wrong version: file is '{got}', playlist wants '{want}' (lengths are no evidence between two named versions)"]
        return False, [f"wrong version: file is '{got}', playlist wants '{want}' ({lengths})"]
    # only generic labels differ (original / extended / edit): here the length is real evidence
    if dd is not None and dd <= 3:
        return True, [f"labelled '{got}' but the same length as the playlist version"]
    return False, [f"wrong version: file is '{got}', playlist wants '{want}' ({lengths})"]


def find_candidates(track: Track, files: list[AudioFile], index: dict[str, set[int]], threshold=0.82):
    tokens = norm(track.title).split()
    pool: set[int] = set(index.get(f"isrc:{track.isrc}", set())) if track.isrc else set()
    for t in tokens:
        pool |= index.get(t, set())
    scored = [(match_score(track, files[i]), files[i]) for i in pool]
    return sorted(((s, f) for s, f in scored if s >= threshold), key=lambda x: -x[0])


def build_index(files: list[AudioFile]) -> dict[str, set[int]]:
    index: dict[str, set[int]] = {}
    for i, f in enumerate(files):
        for tok in set(f.haystack.split()):
            index.setdefault(tok, set()).add(i)
        if f.isrc:
            index.setdefault(f"isrc:{f.isrc}", set()).add(i)
    return index
