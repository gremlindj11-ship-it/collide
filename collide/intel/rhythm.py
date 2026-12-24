"""Bar-aligned rhythm analysis.

Beats come from Rekordbox's own beatgrid when it has one (its analysis files hold every beat and which beat of the bar
it is), so COLLIDE does not re-guess tempo or downbeats. Without a grid, beats are estimated here and the result is
marked lower confidence (see grid.py). Everything is numpy over an FFmpeg decode; nothing is sent anywhere.

Per track:
  density       share of 16th-note slots with a percussive hit (0-1)                      - how busy the drums are
  four_floor    how much the kick lands on every beat (0-1)                                - house/techno vs broken
  syncopation   share of hits that fall between beats rather than on them (0-1)
  swing         how late the off-beat 16ths fall: 0 = straight, 100 = full triplet swing
  bass          share of bars with sustained low end between the kicks (0-1)               - a bassline, not just kicks
  energy        loudness + density per 8 bars, 0-1 (a curve)
  sections      blocks of 8/16/32 bars where the sound changes, labelled intro/build/main/break/outro
  marks         moments measured from the low end leaving and returning (see marks.py); empty when the bar line is unsure
  mix_in/out    where it is easiest to bring the track in / take it out (seconds)
These are measurements of the audio; the labels are heuristics and are named as such in the interface.
"""
from __future__ import annotations

import os
import subprocess

import numpy as np

from ..quality import ffmpeg
from . import grid as gridfit
from . import marks as marking

VERSION = 3
SR = 11025
HOP = 128  # 11.6 ms frames
N_FFT = 1024
STEADY_GRID = 0.6  # below this the tempo moves too much for one straight grid
LAG = N_FFT / SR * 0.88  # a hit shows up in the flux when it enters the window, ~80 ms before its true time (measured)


def _decode(path: str) -> np.ndarray:
    flags = 0x00004000 if os.name == "nt" else 0  # BELOW_NORMAL_PRIORITY_CLASS: never compete with Rekordbox
    p = subprocess.run([ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                       capture_output=True, timeout=600, creationflags=flags)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:120])
    return np.frombuffer(p.stdout[: len(p.stdout) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def _bands(x: np.ndarray):
    """Onset strength (spectral flux) and energy in three bands: low <150 Hz, mid 150-3k, high >4k."""
    n_fft = N_FFT
    n = 1 + (len(x) - n_fft) // HOP
    out_flux, out_e = [], []
    win = np.hanning(n_fft).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, 1 / SR)
    sel = [(freqs >= 30) & (freqs < 150), (freqs >= 150) & (freqs < 3000), freqs >= 4000]
    prev = None
    step = 4096  # frames per chunk, keeps memory small
    for s in range(0, n, step):
        idx = np.arange(n_fft)[None, :] + HOP * np.arange(s, min(n, s + step))[:, None]
        mag = np.abs(np.fft.rfft(x[idx] * win, axis=1))
        e = np.stack([mag[:, m].mean(axis=1) for m in sel], axis=1)
        logm = np.log1p(100 * np.stack([mag[:, m].mean(axis=1) for m in sel], axis=1))
        if prev is not None:
            logm_full = np.vstack([prev, logm])
            flux = np.maximum(np.diff(logm_full, axis=0), 0)
        else:
            flux = np.vstack([np.zeros((1, 3)), np.maximum(np.diff(logm, axis=0), 0)])
        prev = logm[-1:]
        out_flux.append(flux)
        out_e.append(e)
    return np.vstack(out_flux), np.vstack(out_e)


def estimate_grid(flux: np.ndarray, bpm: float) -> tuple[np.ndarray, np.ndarray]:
    """Fallback when Rekordbox has no grid: beats at the given tempo, phase from the kick band, bar starts guessed."""
    fr = SR / HOP
    env = flux[:, 0] + 0.5 * flux[:, 1]
    period = 60 * fr / bpm  # (phase found here is in flux frames; converted back with LAG below)
    best, phase = -1, 0.0
    for ph in np.linspace(0, period, 24, endpoint=False):
        pos = np.arange(ph, len(env) - 1, period).astype(int)
        v = env[pos].sum()
        if v > best:
            best, phase = v, ph
    times = np.arange(phase, len(env) - 1, period) / fr + LAG
    return times, (np.arange(len(times)) % 4) + 1


def find_grid(flux: np.ndarray, energy: np.ndarray, bpm_hint: float = 0.0):
    """(beats, beat numbers, beat confidence, bar confidence) for a track Rekordbox has no grid for, or None."""
    g = gridfit.fit(flux, energy, SR / HOP, LAG)  # the sound first: a tempo written in a file can be wrong or halved
    if g and g["confidence"] >= STEADY_GRID:
        return g["beats"], g["beat_no"], g["confidence"], g["bar_confidence"]
    if bpm_hint:  # a guess, as before: good enough for a rough map, never for marks
        return (*estimate_grid(flux, bpm_hint), 0.3, 0.2)
    return None


def analyse(path: str, beats: np.ndarray | None = None, beat_no: np.ndarray | None = None, bpm_hint: float = 0.0) -> dict:
    x = _decode(path)
    dur = len(x) / SR
    if dur < 20:
        return {"version": VERSION, "error": "too short"}
    flux, en = _bands(x)
    fr = SR / HOP
    fi = lambda t: max(0, int((t - LAG) * fr))
    grid, beat_conf, bar_conf = "rekordbox", 1.0, 1.0
    if beats is None or len(beats) < 16:
        found = find_grid(flux, en, bpm_hint)
        if not found:
            return {"version": VERSION, "error": "no steady beat found"}
        beats, beat_no, beat_conf, bar_conf = found
        grid = "estimated"
    beats = np.asarray(beats, dtype=float)
    beat_no = np.asarray(beat_no, dtype=int)
    beats = beats[beats < dur - 0.05]
    beat_no = beat_no[: len(beats)]
    if len(beats) < 16:
        return {"version": VERSION, "error": "too few beats"}
    period = float(np.median(np.diff(beats)))
    # per-band threshold relative to the band's strong hits (a quarter of its 98th percentile), so sparse kicks are not
    # drowned by a threshold sitting at the noise floor
    thr = np.percentile(flux, 98, axis=0) * 0.25 + 1e-6
    n_beats = len(beats) - 1
    slot = np.zeros((n_beats, 4, 3))
    late = []
    for i in range(n_beats):
        a, b = beats[i], beats[i + 1]
        for k in range(4):
            s, e = fi(a + (b - a) * (k - 0.5) / 4), fi(a + (b - a) * (k + 0.5) / 4)
            if e > s:
                slot[i, k] = flux[s:e].max(axis=0) / thr
        # swing: where the off-beat 16ths (2nd and 4th) actually land. Straight = 0.25 / 0.75 of the beat,
        # full triplet swing = 0.333 / 0.833. Only beats where the hats clearly play there are counted.
        for lo, hi, base in ((0.17, 0.40, 0.25), (0.67, 0.90, 0.75)):
            s, e = fi(a + (b - a) * lo), fi(a + (b - a) * hi)
            if e > s + 2:
                seg = flux[s:e, 2]
                if seg.max() > thr[2] * 1.5:
                    late.append(((s + int(np.argmax(seg))) / fr + LAG - a) / (b - a) - base)
    hit = slot > 1.0
    perc = hit[:, :, 1] | hit[:, :, 2]
    density = float(perc.mean())
    # kick on the beat: in how many beats is the low-band attack ON the beat clearly stronger than anywhere between?
    # (a 4/4 kick: nearly all; kicks on 1 and 3 only: about half; basslines between kicks do not fool it)
    low_on, low_off = slot[:, 0, 0], slot[:, 1:, 0].mean(axis=1)
    kicked = (low_on > low_off * 1.5) & (low_on > 1.0)
    four_floor = float(kicked.mean())
    # syncopation: hits between the beats compared with hits on them, per position (3 off-beat slots, 1 on-beat)
    on = hit[:, 0, :2].mean()
    off = hit[:, 1:, :2].mean()
    syncopation = float(off / (on + off + 1e-9))
    swing = None
    if len(late) >= 24:
        swing = int(np.clip(float(np.median(late)) / (0.333 - 0.25) * 100, 0, 100))
    # bars: start at the first downbeat
    downs = np.where(beat_no == 1)[0]
    first = int(downs[0]) if len(downs) else 0
    bar_starts = beats[first::4]
    bars = []
    for j in range(len(bar_starts) - 1):
        s, e = fi(bar_starts[j]), fi(bar_starts[j + 1])
        if e <= s:
            continue
        b0 = first + j * 4
        between = slot[b0:b0 + 4, 1:, 0].mean() if b0 + 4 <= n_beats else 0
        rms = float(np.sqrt(np.mean(x[max(0, int(bar_starts[j] * SR)):int(bar_starts[j + 1] * SR)] ** 2)) + 1e-9)
        bars.append([20 * np.log10(rms), en[s:e, 0].mean(), en[s:e, 1].mean(), en[s:e, 2].mean(),
                     perc[b0:b0 + 4].mean() if b0 + 4 <= n_beats else 0, between])
    bars = np.array(bars)
    if len(bars) < 8:
        return {"version": VERSION, "error": "too few bars"}
    low_ratio = bars[:, 1] / (bars[:, 1:4].sum(axis=1) + 1e-9)
    bass = float(np.mean((low_ratio > np.percentile(low_ratio, 40) * 0.9) & (bars[:, 5] > 0.6)))
    loud = np.clip((bars[:, 0] + 30) / 24, 0, 1)
    e_bar = 0.6 * loud + 0.4 * np.clip(bars[:, 4] * 1.6, 0, 1)
    # sections: novelty between consecutive 8-bar blocks, boundaries kept on 8-bar lines
    feats = (bars[:, :5] - bars[:, :5].mean(axis=0)) / (bars[:, :5].std(axis=0) + 1e-9)
    blocks = [feats[i:i + 8].mean(axis=0) for i in range(0, len(feats) - 7, 8)]
    nov = [float(np.linalg.norm(blocks[i] - blocks[i - 1])) for i in range(1, len(blocks))]
    cut = [0] + [8 * (i + 1) for i, v in enumerate(nov) if v > max(1.0, np.median(nov) * 1.6)] + [len(bars)]
    sections = []
    for a, b in zip(cut, cut[1:]):
        if b - a < 4:
            continue
        sections.append({"bar": a, "bars": b - a, "start": round(float(bar_starts[a]), 2), "energy": round(float(e_bar[a:b].mean()), 2),
                         "drums": round(float(bars[a:b, 4].mean()), 2), "bass": round(float(np.mean(low_ratio[a:b] > np.percentile(low_ratio, 40))), 2)})
    top = max(s["energy"] for s in sections)
    for i, s in enumerate(sections):
        lab = "main" if s["energy"] >= top - 0.08 else "break" if s["energy"] < top - 0.25 else "build"
        if i == 0 and s["energy"] < top - 0.05:
            lab = "intro"
        if i == len(sections) - 1 and len(sections) > 1 and s["energy"] < top - 0.05:
            lab = "outro"
        s["label"] = lab
    # mix in: the first section with drums; mix out: the last section's start if it is an outro, else 32 bars before the end
    with_drums = [s for s in sections if s["drums"] > 0.25]
    mix_in = (with_drums[0] if with_drums else sections[0])["start"]
    last = sections[-1]
    mix_out = last["start"] if last["label"] == "outro" else float(bar_starts[max(0, len(bars) - 32)])
    drop = next((s["start"] for s in sections if s["label"] == "main"), mix_in)
    curve = [round(float(e_bar[i:i + 8].mean()), 2) for i in range(0, len(e_bar), 8)]
    nb = 400
    peaks = np.abs(x[: len(x) // nb * nb]).reshape(nb, -1).max(axis=1)
    peaks = [round(float(v), 3) for v in peaks / (peaks.max() or 1)]
    odd, even = kicked[::2].mean(), kicked[1::2].mean()
    feel = ("four to the floor" if four_floor > 0.7 else "half-time" if max(odd, even) > 0.6 and min(odd, even) < 0.25
            else "mostly 4/4" if four_floor > 0.45 else "broken")
    found_marks = marking.marks(en, flux, fr, LAG, beats, beat_no, bar_conf)
    return {"version": VERSION, "grid": grid, "grid_conf": beat_conf, "bar_conf": bar_conf, "marks": found_marks["marks"],
            "marks_note": found_marks["note"], "bpm": round(60 / period, 2), "seconds": round(dur, 1), "density": round(density, 3),
            "four_floor": round(four_floor, 3), "syncopation": round(syncopation, 3), "swing": swing, "bass": round(bass, 3),
            "energy": round(float(e_bar.mean()), 3), "curve": curve, "sections": sections, "mix_in": mix_in, "mix_out": round(mix_out, 2),
            "drop": drop, "feel": feel, "bars": len(bars), "peaks": peaks}
