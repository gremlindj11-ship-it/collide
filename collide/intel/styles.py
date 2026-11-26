"""Music style and similarity from MTG's Discogs-EffNet (Essentia models), run with ONNX Runtime.

Model: discogs-effnet-bsdynamic-1 (Music Technology Group, Universitat Pompeu Fabra), CC BY-NC-SA 4.0: personal,
non-commercial use with attribution. Downloaded once (SHA-256 checked), never sent anything; runs offline on the CPU.
Input: Essentia's TensorflowInputMusiCNN mel spectrogram (16 kHz, 512/256 frames, 96 Slaney mel bands to 8 kHz,
log10(1 + 10000 x)), patches of 128 frames. Output per track: 400 Discogs style activations + a 1280-d embedding.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import numpy as np

from ..quality import ffmpeg

MODEL = "discogs-effnet-bsdynamic-1"
SHA256 = "a280825b334797cf677939db8cd5762c0392aedd0ca6415dbc1cd083f045e43c"
URLS = [f"https://essentia.upf.edu/models/feature-extractors/discogs-effnet/{MODEL}.onnx",  # MTG's own copy first
        f"https://github.com/IrosTheBeggar/mStream/releases/download/discovery-models-1/{MODEL}.onnx"]  # mirror; same SHA-256 required
META_URLS = [u.replace(".onnx", ".json") for u in URLS]
SR, NFFT, HOP, BANDS = 16000, 512, 256, 96
VERSION = 2

# Groove families, read off the model's 400 Discogs styles. Measured on 21 of your tracks labelled from their Rekordbox
# genres: separates four-to-the-floor from broken/Latin/hip-hop with AUC 0.94 (COLLIDE 0.9's kick test: 0.73).
FOUR = {"House", "Deep House", "Tech House", "Techno", "Minimal", "Minimal Techno", "Acid House", "Acid", "Progressive House",
        "Deep Techno", "Dub Techno", "Electro House", "Hard Techno", "Tribal House", "Ghetto House", "Hard House", "Euro House",
        "Italo House", "Garage House", "Disco", "Nu-Disco", "Trance", "Hardstyle", "Gabber", "Happy Hardcore", "Schranz",
        "Tech Trance", "Latin"}
BROKEN = {"Breakbeat", "Breaks", "Big Beat", "Jungle", "Drum n Bass", "UK Garage", "Bassline", "Juke", "Breakcore", "Electro",
          "Speed Garage", "Grime", "Dubstep", "Halftime", "Bass Music", "Hip Hop", "Trip Hop", "Boom Bap", "Trap", "Reggaeton",
          "Dancehall", "Ragga", "Salsa", "Cumbia", "Son Montuno", "Cubano", "Funk", "Soul", "Jazzy Hip-Hop", "Hip-House"}


def _slaney_mel(n_fft=NFFT, sr=SR, n_mels=BANDS, fmax=8000.0):
    def hz2mel(f):
        f = np.asarray(f, dtype=float)
        lin = f / (200.0 / 3)
        log = 15.0 + np.log(np.maximum(f, 1e-9) / 1000.0) / (np.log(6.4) / 27.0)
        return np.where(f >= 1000, log, lin)

    def mel2hz(m):
        m = np.asarray(m, dtype=float)
        return np.where(m >= 15.0, 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0)), (200.0 / 3) * m)

    freqs = np.linspace(0, sr / 2, n_fft // 2 + 1)
    pts = mel2hz(np.linspace(hz2mel(0.0), hz2mel(fmax), n_mels + 2))
    fb = np.zeros((n_mels, len(freqs)), dtype=np.float32)
    for i in range(n_mels):
        lo, c, hi = pts[i], pts[i + 1], pts[i + 2]
        up = (freqs - lo) / max(c - lo, 1e-9)
        down = (hi - freqs) / max(hi - c, 1e-9)
        tri = np.maximum(0, np.minimum(up, down))
        s = tri.sum()
        fb[i] = tri / s if s > 0 else tri  # "unit_tri": each band sums to 1
    return fb


_FB = None


def _filterbank():
    """Essentia's own MelBands(96, slaneyMel, unit_tri, 8 kHz) weights, exported once from Essentia (impulse per bin),
    so the model sees exactly the input it was trained on. Falls back to a re-derivation if the file is missing."""
    f = Path(__file__).with_name("data") / "essentia_mel96.npy"
    return np.load(f).astype(np.float32) if f.is_file() else _slaney_mel()


def melspec(x: np.ndarray, power: bool = True) -> np.ndarray:
    global _FB
    if _FB is None:
        _FB = _filterbank()
    n = 1 + (len(x) - NFFT) // HOP
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(NFFT) / NFFT)).astype(np.float32)
    out = np.empty((n, BANDS), dtype=np.float32)
    for s in range(0, n, 4096):
        idx = np.arange(NFFT)[None, :] + HOP * np.arange(s, min(n, s + 4096))[:, None]
        mag = np.abs(np.fft.rfft(x[idx] * win, axis=1)).astype(np.float32)
        spec = mag ** 2 if power else mag
        out[s:s + len(idx)] = np.log10(1 + 10000 * (spec @ _FB.T))
    return out


def decode16k(path: str, max_seconds: float = 300) -> np.ndarray:
    flags = 0x00004000 if os.name == "nt" else 0
    p = subprocess.run([ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-t", str(max_seconds), "-map", "0:a:0", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True, timeout=600, creationflags=flags)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:120])
    return np.frombuffer(p.stdout[: len(p.stdout) // 4 * 4], dtype="<f4")


def available(model_dir: Path) -> bool:
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        return False
    return (Path(model_dir) / f"{MODEL}.onnx").is_file() and (Path(model_dir) / f"{MODEL}.json").is_file()


def cosine(a, b) -> float | None:
    if not a or not b:
        return None
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


class Styles:
    def __init__(self, model_dir: Path):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2  # leave the rest of the laptop alone
        opts.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(str(Path(model_dir) / f"{MODEL}.onnx"), opts, providers=["CPUExecutionProvider"])
        self.classes = json.loads((Path(model_dir) / f"{MODEL}.json").read_text(encoding="utf-8"))["classes"]

    def analyse(self, path: str, power: bool = True) -> dict:
        x = decode16k(path)
        if len(x) < SR * 10:
            return {"version": VERSION, "error": "too short"}
        m = melspec(x, power)
        patches = [m[i:i + 128] for i in range(0, len(m) - 128, 62)]
        if not patches:
            return {"version": VERSION, "error": "too short"}
        acts, embs = [], []
        for i in range(0, len(patches), 32):
            a, e = self.sess.run(None, {"melspectrogram": np.stack(patches[i:i + 32])})
            acts.append(a)
            embs.append(e)
        act, emb = np.concatenate(acts).mean(axis=0), np.concatenate(embs).mean(axis=0)
        top = np.argsort(-act)[:8]
        names = [c.split("---")[-1] for c in self.classes]
        f = float(sum(a for a, n in zip(act, names) if n in FOUR))
        b = float(sum(a for a, n in zip(act, names) if n in BROKEN))
        return {"version": VERSION, "styles": [[self.classes[i].split("---")[-1], round(float(act[i]), 3)] for i in top],
                "genre": self.classes[top[0]].split("---")[0],
                "four": round(f / (f + b + 1e-9), 3), "emb": [round(float(v), 4) for v in emb[::4]]}  # 320-d is plenty for similarity


def ensure_model(model_dir: Path, fetch=None) -> bool:
    """Download the model once, verify its SHA-256, keep it. fetch(url)->bytes is injectable for tests."""
    import hashlib

    model_dir = Path(model_dir)
    f, meta = model_dir / f"{MODEL}.onnx", model_dir / f"{MODEL}.json"
    if f.is_file() and meta.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == SHA256:
        return True
    model_dir.mkdir(parents=True, exist_ok=True)
    if fetch is None:
        import urllib.request

        fetch = lambda u: urllib.request.urlopen(u, timeout=120).read()
    for u, mu in zip(URLS, META_URLS):
        try:
            data = fetch(u)
            if hashlib.sha256(data).hexdigest() != SHA256:
                continue  # wrong or tampered file: never used
            (model_dir / f"{MODEL}.part").write_bytes(data)
            os.replace(model_dir / f"{MODEL}.part", f)
            meta.write_bytes(fetch(mu))
            json.loads(meta.read_text(encoding="utf-8"))
            return True
        except Exception:
            continue
    return False
