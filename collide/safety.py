"""Checks made before COLLIDE opens a file with a decoder, and helpers for writing untrusted text.

Everything about a file that arrives from outside (its name, its tags, its contents) is treated as
untrusted. These checks reduce risk; they do not prove a file is harmless, and COLLIDE never says so.

Order of checks for a new file:
  1. the name      - no hidden direction-override characters, no executable extension anywhere in it
  2. the kind      - not a link; the first bytes look like the audio format the extension claims
  3. Defender      - (Windows, files outside your existing music folders) real-time protection is on and
                     an on-demand scan of this one file reports nothing
  4. full decode   - done afterwards by quality.py and fingerprint.py through FFmpeg

If a check cannot be completed, the file is NOT verified: it waits, with the reason shown.
"""
from __future__ import annotations

import json
import os
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

DANGEROUS_EXT = {
    ".exe", ".scr", ".com", ".pif", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta",
    ".msi", ".msp", ".dll", ".cpl", ".lnk", ".url", ".jar", ".reg", ".iso", ".img", ".vhd", ".chm", ".appx", ".msix",
    ".docm", ".xlsm", ".zip", ".rar", ".7z", ".cab", ".html", ".htm", ".svg",
}
# harmless link files people keep beside downloads are listed, never opened
_BIDI = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069", "\u200e", "\u200f"}

# first bytes that are definitely not audio
_BAD_MAGIC = [
    (b"MZ", "a Windows program"), (b"\x7fELF", "a Linux program"), (b"PK\x03\x04", "a zip archive"), (b"Rar!", "a RAR archive"),
    (b"7z\xbc\xaf", "a 7-zip archive"), (b"\xd0\xcf\x11\xe0", "an Office/installer file"), (b"L\x00\x00\x00\x01\x14\x02", "a Windows shortcut"),
    (b"#!", "a script"), (b"%PDF", "a PDF"), (b"<?xml", "an XML document"), (b"<!DOC", "a web page"), (b"<html", "a web page"),
    (b"<scr", "a script"), (b"\xca\xfe\xba\xbe", "a Java/Mac program"), (b"MSCF", "a cabinet archive"), (b"[Inte", "an internet shortcut"),
]


def name_problem(path) -> str:
    """'' if the file name is plain; otherwise why it is refused. Never opens the file."""
    name = Path(path).name
    if any(c in _BIDI for c in name):
        return "the file name contains hidden text-direction characters, a trick used to disguise programs as music"
    if any(unicodedata.category(c) == "Cc" for c in name):
        return "the file name contains control characters"
    inner = [s.lower() for s in Path(name).suffixes[:-1]]
    hit = next((s for s in inner if s in DANGEROUS_EXT - {".url", ".html", ".htm", ".svg", ".zip", ".rar", ".7z"}), "")
    if hit:
        return f"the file name hides a program extension ('{hit}') before the audio one"
    if name != name.rstrip(" ."):
        return "the file name ends in a dot or space, which Windows handles inconsistently"
    return ""


def sniff(path) -> tuple[str, str]:
    """(kind, problem). kind is the audio container the first bytes show ('' if not recognised);
    problem is non-empty when the bytes are definitely something that is not audio."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64)
    except OSError as e:
        return "", f"could not be opened ({type(e).__name__})"
    if len(head) < 12:
        return "", "the file is too small to be audio"
    for magic, what in _BAD_MAGIC:
        if head.startswith(magic) or head.lstrip(b"\xef\xbb\xbf \r\n\t").lower().startswith(magic.lower()) and magic[:1] in b"<#[":
            return "", f"this is not audio: it starts like {what}"
    if head.startswith(b"fLaC"):
        return "flac", ""
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE" or head.startswith(b"RF64"):
        return "wav", ""
    if head.startswith(b"FORM") and head[8:12] in (b"AIFF", b"AIFC"):
        return "aiff", ""
    if head.startswith(b"OggS"):
        return "ogg", ""
    if head[4:8] == b"ftyp":
        return "mp4", ""
    if head.startswith(b"ID3") or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mpeg", ""
    return "", ""


_EXPECT = {".flac": {"flac"}, ".wav": {"wav"}, ".aiff": {"aiff"}, ".aif": {"aiff"}, ".ogg": {"ogg"}, ".opus": {"ogg"},
           ".m4a": {"mp4"}, ".aac": {"mp4", "mpeg", ""}, ".mp3": {"mpeg"}}


def inspect(path) -> str:
    """'' if the file may go on to be decoded, otherwise the reason it is refused (fail closed)."""
    p = Path(path)
    problem = name_problem(p)
    if problem:
        return problem
    try:
        if p.is_symlink() or not p.is_file():
            return "it is a link, not a real file"
        # junctions and symlinks only: cloud-synced files (OneDrive) also carry a reparse point and are real files
        if os.name == "nt" and getattr(os.lstat(p), "st_reparse_tag", 0) in (0xA000000C, 0xA0000003):
            return "it is a Windows link, not a real file"
    except (OSError, AttributeError):
        return "it could not be examined"
    kind, problem = sniff(p)
    if problem:
        return problem
    want = _EXPECT.get(p.suffix.lower())
    if want is None:
        return "not a supported audio type"
    if kind == "flac" and p.suffix.lower() == ".flac" or kind in want:
        return ""
    if kind == "":
        return f"the first bytes do not look like {p.suffix.lower()} audio; it is not trusted until a clean copy is found"
    return f"the name says {p.suffix.lower()} but the contents are {kind}; a mislabelled file is not trusted"


def blocked_in(folder) -> list[tuple[str, str]]:
    """Non-audio files in a folder that COLLIDE refuses to touch, with the reason. They are listed, never opened."""
    out = []
    root = Path(folder)
    if not root.is_dir():
        return out
    for f in sorted(root.rglob("*")):
        try:
            if not f.is_file():
                continue
        except OSError:
            continue
        ext = f.suffix.lower()
        if ext in (".url",):
            continue  # an internet shortcut left beside a download; ignored
        if ext in DANGEROUS_EXT:
            out.append((str(f), f"'{ext}' files can run code or hide other files; COLLIDE does not open them"))
        elif name_problem(f):
            out.append((str(f), name_problem(f)))
    return out


# ------------------------------------------------------------------ Microsoft Defender (Windows)

IS_WINDOWS = os.name == "nt"
RUN = subprocess.run  # replaced in tests
_status_cache: dict = {}


def _mpcmdrun() -> str | None:
    platform = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows Defender" / "Platform"
    try:
        versions = sorted((d for d in platform.iterdir() if (d / "MpCmdRun.exe").is_file()), key=lambda d: [int(x) if x.isdigit() else 0 for x in d.name.replace("-", ".").split(".")])
        if versions:
            return str(versions[-1] / "MpCmdRun.exe")
    except OSError:
        pass
    fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
    return str(fallback) if fallback.is_file() else None


def defender_status(refresh: bool = False) -> tuple[bool, str]:
    """(ok, detail). ok only when Defender antivirus AND real-time protection are confirmed on."""
    if _status_cache and not refresh:
        return _status_cache["v"]
    try:
        p = RUN(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-MpComputerStatus | Select-Object AntivirusEnabled,RealTimeProtectionEnabled,AntivirusSignatureAge | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=60)
        info = json.loads(p.stdout or "{}")
        if p.returncode != 0 or not isinstance(info, dict):
            raise ValueError("no answer")
        if not info.get("AntivirusEnabled"):
            v = (False, "Microsoft Defender antivirus is switched off")
        elif not info.get("RealTimeProtectionEnabled"):
            v = (False, "Microsoft Defender real-time protection is switched off")
        elif int(info.get("AntivirusSignatureAge", 0) or 0) > 14:
            v = (False, f"Microsoft Defender's definitions are {info['AntivirusSignatureAge']} days old; update Windows Security")
        else:
            v = (True, "Microsoft Defender is on and up to date")
    except Exception as e:
        v = (False, f"Microsoft Defender's status could not be read ({type(e).__name__})")
    _status_cache["v"] = v
    return v


def defender_scan(path) -> tuple[str, str]:
    """('clean' | 'threat' | 'unknown', detail) for one file. Nothing is removed by this scan."""
    exe = _mpcmdrun()
    if not exe:
        return "unknown", "Microsoft Defender's scanner (MpCmdRun.exe) was not found"
    try:
        p = RUN([exe, "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return "unknown", "the Defender scan did not finish in ten minutes"
    except OSError as e:
        return "unknown", f"the Defender scan could not start ({type(e).__name__})"
    if p.returncode == 0:
        return "clean", "Defender scan found nothing"
    if p.returncode == 2:
        return "threat", "Microsoft Defender flagged this file"
    return "unknown", f"the Defender scan ended with code {p.returncode}"


def defender_check(path) -> tuple[str, str]:
    """Status then scan. 'skipped' on other systems."""
    if not IS_WINDOWS:
        return "skipped", ""
    ok, detail = defender_status()
    if not ok:
        return "unknown", detail
    return defender_scan(path)


# ------------------------------------------------------------------ provenance

def zone_origin(path) -> str:
    """The website a browser recorded for this download (Windows 'Mark of the Web'), host name only. '' if none."""
    if not IS_WINDOWS:
        return ""
    try:
        with open(str(path) + ":Zone.Identifier", encoding="utf-8", errors="replace") as fh:
            text = fh.read(4096)
    except OSError:
        return ""
    for key in ("HostUrl=", "ReferrerUrl="):
        for line in text.splitlines():
            if line.startswith(key):
                host = urlparse(line[len(key):].strip()).hostname or ""
                if host:
                    return host.lower()[:120]
    return ""


SOURCES = {
    "purchased": "Bought (Bandcamp, Beatport, Juno, etc.)",
    "artist": "Given by the artist or label (promo, free download)",
    "open-licence": "Open licence (Creative Commons, netlabel)",
    "own": "My own rip, recording or production",
    "unknown": "Not recorded",
}


# ------------------------------------------------------------------ writing untrusted text

def csv_safe(value):
    """Stop a spreadsheet treating a cell as a formula. Track titles and file names can start with = + - @."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
