"""Audio quality checks: bitrate, decode errors, truncation and fake high-quality files."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass, field

from .core import AudioFile, Cache

SR = 44100
FRAME = 8192


@dataclass
class Quality:
    label: str = ""  # e.g. "FLAC", "MP3 320"
    problems: list[str] = field(default_factory=list)  # minor: below target bitrate
    bad: list[str] = field(default_factory=list)  # serious: corrupt, truncated, fake
    cutoff_khz: float | None = None
    deep: bool = False
    complete: bool = False  # every check ran to the end; only then can a file be verified
    incomplete: str = ""  # why not, in plain words
    failed: bool = False  # unreadable or undecodable: nothing a human review can fix
    notes: list[str] = field(default_factory=list)  # worth knowing, never a reason to hold a file back

    def rank(self, lossless: bool) -> int:
        """Higher is better. A fake FLAC ranks below an honest 320."""
        if self.bad:
            return 0
        if self.problems:
            return 1
        return 3 if lossless else 2

    @property
    def summary(self) -> str:
        return "; ".join(self.bad + self.problems)


def ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


class DecodeError(Exception):
    pass


def stream_spectrum(path: str, duration: float = 0.0, chunk_seconds: float = 4.0, max_frames: int = 300, stats: dict | None = None):
    """Decode the whole file WITHOUT holding it in memory.

    Reads FFmpeg's output a few seconds at a time, counts every sample (to detect truncation) and
    keeps a running average spectrum from frames spread across the middle 60% of the track.
    Returns (average_power_spectrum or None, seconds_decoded, stderr_text, exit_code).
    """
    import numpy as np

    import tempfile

    errors = tempfile.TemporaryFile()  # a file, not a pipe: a damaged track can print more than a pipe holds, which would hang the decode
    proc = subprocess.Popen(
        [ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
        stdout=subprocess.PIPE, stderr=errors,
    )
    window = np.hanning(FRAME)
    acc, used, total = np.zeros(FRAME // 2 + 1), 0, 0
    chunk_bytes = int(chunk_seconds * SR) * 2
    lo, hi = duration * 0.2, duration * 0.8 if duration else float("inf")
    span_chunks = max(1.0, (hi - lo) / chunk_seconds) if duration else 60.0
    per_chunk = max(1, int(round(max_frames / span_chunks)))
    try:
        while True:
            buf = proc.stdout.read(chunk_bytes)
            if not buf:
                break
            at = total / SR
            total += len(buf) // 2
            if stats is not None:
                y = np.frombuffer(buf[: len(buf) // 2 * 2], dtype="<i2")
                full = np.abs(y.astype(np.int32)) >= 32766
                # a clipped stretch = 3 or more consecutive samples pinned at full scale
                stats["clip_runs"] = stats.get("clip_runs", 0) + int(np.count_nonzero(full[2:] & full[1:-1] & full[:-2] & ~np.concatenate(([False], full[:-3]))))
                if lo <= at <= hi and len(y) and not y.any():
                    stats["dead"] = stats.get("dead", 0.0) + len(y) / SR
                    stats.setdefault("dead_at", at)
            if lo <= at <= hi and used < max_frames * 2:
                x = np.frombuffer(buf[: len(buf) // 2 * 2], dtype="<i2")
                n = len(x) // FRAME
                for i in (np.unique(np.linspace(0, n - 1, min(n, per_chunk)).astype(int)) if n else []):
                    acc += np.abs(np.fft.rfft(x[i * FRAME : (i + 1) * FRAME].astype(np.float64) * window)) ** 2
                    used += 1
        code = proc.wait(timeout=30)
        errors.seek(0)
        err = errors.read(20000).decode("utf-8", "replace").strip()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        errors.close()
    return (acc / used if used >= 20 else None), total / SR, err, code


def _decode(path: str) -> tuple[bytes, str]:
    """Whole-file decode into memory. Only for short test clips; real checks use stream_spectrum."""
    p = subprocess.run(
        [ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
        capture_output=True,
        timeout=600,
    )
    return p.stdout, p.stderr.decode("utf-8", "replace").strip()


def cutoff_from_spectrum(power) -> float | None:
    """sharp_cutoff() on an already-averaged power spectrum."""
    import numpy as np

    db = 10 * np.log10(power + 1e-9)
    db = np.convolve(db, np.ones(19) / 19, mode="same")
    hz = SR / FRAME
    w, gap = int(400 / hz), int(150 / hz)
    top = int(21000 / hz)
    best_drop, best_f = 0.0, None
    for f0 in range(13000, 20800, 100):
        i = int(f0 / hz)
        below = db[i - gap - w : i - gap].mean()
        above = db[i + gap : i + gap + w].mean()
        if below - above > best_drop and db[i + gap : top].mean() <= below - 20:
            best_drop, best_f = below - above, f0
    return best_f / 1000 if best_f and best_drop >= 20 else None


def sharp_cutoff(pcm: bytes) -> float | None:
    """Find a lossy-encoder style 'brick wall' in the spectrum; returns kHz or None.

    Lossy encoders throw away everything above a fixed frequency (about 16 kHz at
    128 kbps, 19 kHz at 192, 20+ kHz at 320). Real lossless audio rolls off gradually.
    A file that claims to be lossless/320 but has a wall at 16 kHz was upscaled.
    """
    import numpy as np

    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2")
    x = x[int(len(x) * 0.2) : int(len(x) * 0.8)]
    n_frames = len(x) // FRAME
    if n_frames < 20:
        return None
    window = np.hanning(FRAME)
    picks = np.unique(np.linspace(0, n_frames - 1, min(n_frames, 300)).astype(int))
    acc = np.zeros(FRAME // 2 + 1)
    for i in picks:
        seg = x[i * FRAME : (i + 1) * FRAME].astype(np.float64)
        acc += np.abs(np.fft.rfft(seg * window)) ** 2
    db = 10 * np.log10(acc / len(picks) + 1e-9)
    db = np.convolve(db, np.ones(19) / 19, mode="same")
    hz = SR / FRAME
    w, gap = int(400 / hz), int(150 / hz)
    top = int(21000 / hz)
    best_drop, best_f = 0.0, None
    for f0 in range(13000, 20800, 100):
        i = int(f0 / hz)
        below = db[i - gap - w : i - gap].mean()
        above = db[i + gap : i + gap + w].mean()
        stays_down = db[i + gap : top].mean() <= below - 20
        if below - above > best_drop and stays_down:
            best_drop, best_f = below - above, f0
    return best_f / 1000 if best_f and best_drop >= 20 else None


# What the spectrum can and cannot show. A hard wall below ~19.3 kHz in a file sold as lossless or 320 is what a
# lossy encoder leaves behind, so it is good evidence of an upscale - but old tape and vinyl transfers, some
# dark masters and deliberately band-limited music can look the same, and a high-bitrate lossy source re-saved
# as FLAC leaves no wall at all. So a finding is worded as a question and sent to review, and no finding is not proof
# of a clean lossless source.
def _source_guess(khz: float) -> str:
    for limit, name in ((16.3, "128 kbps or lower"), (17.6, "about 160 kbps"), (19.3, "about 192 kbps"), (19.9, "about 256 kbps")):
        if khz < limit:
            return name
    return "about 320 kbps"


QUALITY_VERSION = 4  # bump whenever the checks change, so earlier verdicts are not trusted


def check(f: AudioFile, cache: Cache | None = None, min_kbps: int = 320, deep: bool = True) -> Quality:
    """Check one file. `complete` is False when the decode checks could not run (no FFmpeg, or
    deep=False); an incomplete check is never cached and must never count as verified."""
    key = Cache.key(f.path, f.size, f.mtime) + f"|q{QUALITY_VERSION}|{min_kbps}"
    store = cache.data.setdefault("quality", {}) if cache is not None else {}
    if key in store:
        try:
            return Quality(**store[key])
        except TypeError:
            store.pop(key, None)
    q = Quality(label=f.codec.upper() if f.lossless else f"{f.codec.upper()} {f.bitrate}")
    if f.error:
        q.bad.append(f.error)
        q.failed = True
    elif not f.lossless and f.bitrate < min_kbps - 8:
        if f.codec == "mp3" and f.bitrate_mode == "vbr" and f.bitrate >= 215 and min_kbps >= 300:
            # high-quality VBR (LAME V0 averages roughly 220-260) is not a "low bitrate" file
            q.notes.append(f"variable bitrate, averaging {f.bitrate} kbps{' (' + f.encoder + ')' if f.encoder else ''}: the high-quality VBR range, not a constant 320")
        else:
            q.problems.append(f"{f.bitrate} kbps{' average, variable bitrate' if f.bitrate_mode in ('vbr', 'abr') else ''} (below {min_kbps})")
    if not deep or f.error:
        return q
    if not ffmpeg():
        q.incomplete = "FFmpeg is not installed, so the file could not be decoded and checked"
        return q
    try:
        stats: dict = {}
        power, decoded, err, code = stream_spectrum(f.path, f.duration, stats=stats)
    except Exception as e:
        q.bad.append(f"could not be decoded ({type(e).__name__})")
        q.failed = True
        return q
    q.deep = True
    if decoded <= 0:
        q.bad.append("cannot be decoded")
        q.failed = True
    else:
        if code != 0:
            q.bad.append(f"the decoder stopped with an error (exit code {code})" + (": " + err.splitlines()[0][:100] if err else ""))
        elif err:
            q.bad.append("decode errors (file is damaged): " + err.splitlines()[0][:120])
        if f.duration and decoded < f.duration - 3:
            q.bad.append(f"truncated: plays {decoded:.0f}s of {f.duration:.0f}s")
        if power is None:
            if decoded >= 30:
                q.incomplete = "too little audio could be sampled to judge the quality"
        else:
            q.cutoff_khz = cutoff_from_spectrum(power)
            c = q.cutoff_khz
            if c and f.lossless:
                q.bad.append(f"fake lossless? audio stops at {c:.1f} kHz like a lossy file ({_source_guess(c)})")
            elif c and f.bitrate >= 300 and c < 19.3:
                q.bad.append(f"upscaled? audio stops at {c:.1f} kHz, typical of {_source_guess(c)}")
        per_min = stats.get("clip_runs", 0) / max(decoded / 60, 0.5)
        if f.lossless and per_min >= 30:
            # only said of lossless files: decoding ANY lossy file overshoots and pins samples, which proves nothing about the master
            q.notes.append(f"clipping: about {per_min:.0f} flat-topped peaks a minute. A loud master or a bad rip; it will not get cleaner on a big system")
        if stats.get("dead", 0) >= 4:
            q.notes.append(f"{stats['dead']:.0f}s of total digital silence in the middle (first around {int(stats['dead_at']) // 60}:{int(stats['dead_at']) % 60:02d}). Could be a breakdown; could be a damaged download. Skim it")
    q.complete = not q.incomplete
    if q.complete and cache is not None:
        store[key] = asdict(q)
    return q
