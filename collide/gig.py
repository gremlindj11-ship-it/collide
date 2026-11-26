"""Gig prep in one place: is this set ready to play, a cheat sheet, and packing it onto a drive."""
from __future__ import annotations

import html
import os
import shutil
from pathlib import Path

from .core import Track, mmss
from .output import safe_name
from .setorder import DEFAULT_KIT, Equipment, difficulty, explain, transition

EVERY_PLAYER = {".mp3", ".wav", ".aiff", ".aif", ".m4a", ".aac"}


def readiness(order: list[Track], files: dict[str, str], status: dict[str, tuple[str, str]], target: Path | None = None) -> list[dict]:
    """Plain checks, worst first. Each is {"level": "bad"|"warn"|"ok", "text": str}."""
    checks: list[dict] = []
    if not files and not status:
        return [{"level": "warn", "text": "No audio linked yet. Run 'build' first so the set can be checked against your files."}]
    missing = [t for t in order if t.id not in files]
    if missing:
        names = ", ".join(t.display for t in missing[:4]) + (f" and {len(missing) - 4} more" if len(missing) > 4 else "")
        checks.append({"level": "bad", "text": f"{len(missing)} of {len(order)} tracks have no audio file: {names}"})
    flagged = [(t, status[t.id]) for t in order if t.id in status and status[t.id][0] in ("Quality review", "Wrong version", "Waiting", "Being checked")]
    unchecked = sum(1 for t in order if t.id in files and status.get(t.id, ("",))[0] in ("Not checked", "In rekordbox, not checked"))
    if unchecked:
        checks.append({"level": "warn", "text": f"{unchecked} tracks have a file that COLLIDE has not quality-checked."})
    for t, (state, fix) in flagged[:6]:
        checks.append({"level": "warn", "text": f"{t.display}: {state.lower()}. {fix}"})
    if len(flagged) > 6:
        checks.append({"level": "warn", "text": f"{len(flagged) - 6} more tracks have quality or version warnings (see the report)."})
    have = [files[t.id] for t in order if t.id in files and os.path.isfile(files[t.id])]
    newer_only = [p for p in have if Path(p).suffix.lower() not in EVERY_PLAYER]
    if newer_only:
        kinds = ", ".join(sorted({Path(p).suffix.lower().lstrip(".").upper() for p in newer_only}))
        checks.append({"level": "warn", "text": f"{len(newer_only)} files are {kinds}. Older club players cannot read these; check the booth's players or convert to WAV/AIFF."})
    total = sum(os.path.getsize(p) for p in have)
    big = [p for p in have if os.path.getsize(p) >= 4 * 1024**3]
    if big:
        checks.append({"level": "bad", "text": f"{len(big)} files are over 4 GB and will not copy to a FAT32 drive."})
    if target and target.exists():
        free = shutil.disk_usage(target).free
        if total > free:
            checks.append({"level": "bad", "text": f"Not enough space: the set needs {total / 1e9:.1f} GB and the drive has {free / 1e9:.1f} GB free."})
    hard = sum(1 for a, b in zip(order, order[1:]) if difficulty(a, b) == "hard")
    if hard:
        checks.append({"level": "warn", "text": f"{hard} transitions in this order are hard blends or cuts. They are marked on the gig sheet."})
    minutes = sum(t.duration for t in order) / 60
    checks.append({"level": "ok", "text": f"{len(order)} tracks, about {minutes:.0f} minutes if played in full, {total / 1e6:.0f} MB."})
    if not any(c["level"] == "bad" for c in checks):
        checks.insert(0, {"level": "ok", "text": "Nothing blocking. This set can be packed."})
    return sorted(checks, key=lambda c: {"bad": 0, "warn": 1, "ok": 2}[c["level"]])


def gig_sheet(title: str, order: list[Track], level: str = "blend", kit: Equipment = DEFAULT_KIT) -> str:
    """A printable one-page cheat sheet. FLOW gets plain words; higher levels get the numbers."""
    e = html.escape
    rows = []
    for i, t in enumerate(order):
        if i:
            prev = order[i - 1]
            note = explain(prev, t, kit) if level == "flow" else transition(prev, t)[1]
            d = difficulty(prev, t)
        else:
            note, d = "Opener", ""
        rows.append(
            f"<tr><td class=n>{i + 1}</td><td><b>{e(t.title)}</b>{' <i>(' + e(t.version) + ')</i>' if t.version else ''}<br><span>{e(t.artist)}</span></td>"
            f"<td class=n>{round(t.bpm_eff) if t.bpm_eff else ''}</td><td class=n>{e(t.camelot)}</td><td class=n>{mmss(t.duration)}</td>"
            f"<td><span class='d {d}'>{d}</span> {e(note)}</td></tr>"
        )
    return (
        "<!doctype html><meta charset=utf-8><title>" + e(title) + " - gig sheet</title><style>"
        "body{font:13px/1.35 system-ui,sans-serif;margin:18px;color:#111}h1{font-size:18px;margin:0 0 2px}p{margin:0 0 10px;color:#555}"
        "table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ccc;padding:5px 6px;text-align:left;vertical-align:top}"
        "th{font-size:11px;color:#555}.n{white-space:nowrap;font-variant-numeric:tabular-nums}span{color:#555}"
        ".d{font-size:10px;font-weight:700;text-transform:uppercase;border:1px solid #999;border-radius:3px;padding:0 4px;color:#333}.d:empty{display:none}.hard{background:#111;color:#fff;border-color:#111}"
        "@media print{body{margin:8mm}tr{break-inside:avoid}}</style>"
        f"<h1>{e(title)}</h1><p>{len(order)} tracks. Tempo and key are Spotify's numbers until local analysis is added, so trust your ears over this sheet.</p>"
        "<table><tr><th>#</th><th>Track</th><th>BPM</th><th>Key</th><th>Length</th><th>Getting in from the previous track</th></tr>" + "".join(rows) + "</table>"
    )


def pack(title: str, order: list[Track], files: dict[str, str], dest_root: Path, level: str = "blend", kit: Equipment = DEFAULT_KIT) -> tuple[Path, int]:
    """Copy the set to a folder in playing order, with a playlist and the gig sheet.
    Numbered file names mean it plays in order on anything that reads a folder."""
    dest = dest_root / "COLLIDE" / safe_name(title)
    dest.mkdir(parents=True, exist_ok=True)
    lines, copied = ["#EXTM3U"], 0
    for i, t in enumerate(order, 1):
        src = files.get(t.id)
        if not src or not os.path.isfile(src):
            continue
        name = f"{i:02d} - {safe_name(t.display, 110)}{Path(src).suffix.lower()}"
        if not (dest / name).exists():
            shutil.copy2(src, dest / name)
        copied += 1
        lines += [f"#EXTINF:{round(t.duration)},{t.display}", name]
    (dest / f"{safe_name(title)}.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (dest / "gig sheet.html").write_text(gig_sheet(title, order, level, kit), encoding="utf-8")
    return dest, copied


# ------------------------------------------------------------------ drives and packing (0.8)

NO_CDJ = {".ogg", ".opus"}            # no Pioneer/AlphaTheta club player reads these
NEWER_CDJ = {".flac", ".alac"}        # CDJ-2000NXS2 and later; not the older ones
VOLUME = None                          # tests replace this with a function(path) -> dict


def volume_info(path) -> dict:
    """{"fs", "label", "removable", "free", "total"} for the drive holding `path`. fs is '' when it cannot be told.
    Reads only; nothing here can change or format a drive."""
    if VOLUME is not None:
        return VOLUME(path)
    info = {"fs": "", "label": "", "removable": None, "free": 0, "total": 0}
    p = Path(path)
    try:
        usage = shutil.disk_usage(p)
        info["free"], info["total"] = usage.free, usage.total
    except OSError:
        return info
    if os.name == "nt":
        try:
            import ctypes

            root = os.path.splitdrive(str(p.resolve()))[0] + "\\"
            label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
            if ctypes.windll.kernel32.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261):
                info["fs"], info["label"] = fs.value, label.value
            info["removable"] = ctypes.windll.kernel32.GetDriveTypeW(root) == 2
        except Exception:
            pass
    return info


def drives() -> list[dict]:
    """Removable drives that are plugged in (Windows). Empty elsewhere; a folder path always works too."""
    out = []
    if os.name != "nt":
        return out
    try:
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            root = f"{chr(65 + i)}:\\"
            if mask >> i & 1 and ctypes.windll.kernel32.GetDriveTypeW(root) == 2:
                v = volume_info(root)
                out.append({"path": root, "label": v["label"], "fs": v["fs"], "free": v["free"], "total": v["total"]})
    except Exception:
        pass
    return out


def usb_checks(target, files: list[str]) -> list[dict]:
    """Is this drive (or folder) fit to take these files and be read by club players? COLLIDE never formats anything."""
    checks: list[dict] = []
    target = Path(target)
    if not target.exists():
        return [{"level": "bad", "text": f"{target} is not there. Plug the drive in, or check the path."}]
    v = volume_info(target)
    have = [p for p in files if os.path.isfile(p)]
    total = sum(os.path.getsize(p) for p in have)
    fs = v["fs"].upper()
    if fs in ("FAT32", "FAT"):
        checks.append({"level": "ok", "text": "Drive is FAT32, which every CDJ reads."})
    elif fs == "EXFAT":
        checks.append({"level": "warn", "text": "Drive is exFAT. The CDJ-3000 family reads it; the CDJ-2000NXS2 and older do not. If you do not know the booth, use a FAT32 drive."})
    elif fs:
        checks.append({"level": "bad", "text": f"Drive is {v['fs']}, which CDJs cannot read. COLLIDE will not format it: back the drive up and reformat it as FAT32 yourself in Windows (that erases it)."})
    else:
        checks.append({"level": "warn", "text": "The drive's format could not be read here. Check it is FAT32 before a gig (File Explorer > right-click the drive > Properties)."})
    if v["removable"] is False:
        checks.append({"level": "warn", "text": "This is not a removable drive, so it is being treated as a plain folder."})
    if v["free"] and total > v["free"] * 0.98:
        checks.append({"level": "bad", "text": f"Not enough room: the set is {total / 1e9:.2f} GB and the drive has {v['free'] / 1e9:.2f} GB free."})
    elif v["free"]:
        checks.append({"level": "ok", "text": f"Room: the set is {total / 1e9:.2f} GB; {v['free'] / 1e9:.1f} GB free."})
    big = [p for p in have if os.path.getsize(p) >= 4 * 1024**3]
    if big and fs not in ("EXFAT",):
        checks.append({"level": "bad", "text": f"{len(big)} files are over 4 GB, the largest FAT32 can hold."})
    never = [Path(p).name for p in have if Path(p).suffix.lower() in NO_CDJ]
    if never:
        checks.append({"level": "bad", "text": f"{len(never)} files are OGG/Opus, which no CDJ plays: {', '.join(never[:3])}{' ...' if len(never) > 3 else ''}. Get an MP3/AIFF/WAV copy; converting OGG to MP3 loses quality twice."})
    newer = [p for p in have if Path(p).suffix.lower() in NEWER_CDJ]
    if newer:
        checks.append({"level": "warn", "text": f"{len(newer)} files are FLAC, which only the CDJ-2000NXS2 and later play. AIFF or WAV copies work everywhere."})
    if (target.anchor and (Path(target.anchor) / "PIONEER").is_dir()) or (target / "PIONEER").is_dir():
        checks.append({"level": "ok", "text": "This drive already has a rekordbox export on it (PIONEER folder). COLLIDE adds its own folder beside it and touches nothing of rekordbox's."})
    else:
        checks.append({"level": "warn", "text": "No rekordbox export on this drive yet. Players can browse COLLIDE's folder, but cues, grids and playlists only appear after you export from rekordbox."})
    return checks


def _sha(path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def pack_verified(title: str, order: list[Track], files: dict[str, str], dest_root: Path, level: str = "blend", kit: Equipment = DEFAULT_KIT, progress=None) -> dict:
    """pack(), then proof: every copy is read back and compared with its source byte for byte (SHA-256).
    An existing file of the same name with different contents is never overwritten; the new copy gets its own name.
    Returns {"folder", "copied", "already", "verified", "failed": [names], "missing": [track names]}."""
    dest = dest_root / "COLLIDE" / safe_name(title)
    dest.mkdir(parents=True, exist_ok=True)
    lines, report = ["#EXTM3U"], {"folder": str(dest), "copied": 0, "already": 0, "verified": 0, "failed": [], "missing": []}
    for i, t in enumerate(order, 1):
        src = files.get(t.id)
        if not src or not os.path.isfile(src):
            report["missing"].append(t.display)
            continue
        want = _sha(src)
        out = dest / f"{i:02d} - {safe_name(t.display, 110)}{Path(src).suffix.lower()}"
        if out.exists() and _sha(out) == want:
            report["already"] += 1
        else:
            n = 2
            while out.exists():
                out = out.with_name(f"{out.stem} ({n}){out.suffix}")
                n += 1
            part = out.with_name(out.name + ".part")
            try:
                shutil.copyfile(src, part)
                os.replace(part, out)
                report["copied"] += 1
            except OSError as e:
                report["failed"].append(f"{out.name}: could not be written ({type(e).__name__})")
                if part.exists():
                    part.unlink()
                continue
        if _sha(out) == want:
            report["verified"] += 1
            lines += [f"#EXTINF:{round(t.duration)},{t.display}", out.name]
        else:
            report["failed"].append(f"{out.name}: the copy on the drive does not match the original (bad drive or cable?)")
        if progress:
            progress(f"{i}/{len(order)} {out.name}")
    (dest / f"{safe_name(title)}.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (dest / "gig sheet.html").write_text(gig_sheet(title, order, level, kit), encoding="utf-8")
    return report
