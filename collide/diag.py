"""Self-check written each time COLLIDE starts: what works on THIS computer, measured, not assumed.
Saved as <data>/diagnostics.json. Read-only: it inspects Rekordbox's window (UI Automation) but never clicks or types."""
from __future__ import annotations

import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

UIA_PROBE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$p = Get-Process rekordbox -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $p) { '{"running": false}'; exit }
$cond = New-Object System.Windows.Automation.PropertyCondition($A::ProcessIdProperty, $p.Id)
$wins = $A::RootElement.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
$out = @()
foreach ($w in $wins) {
  $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
  $types = @{}; $named = @()
  foreach ($e in $all) {
    $t = $e.Current.ControlType.ProgrammaticName -replace 'ControlType.', ''
    $types[$t] = 1 + [int]$types[$t]
    if ($e.Current.Name -and $named.Count -lt 60) { $named += ($t + ': ' + $e.Current.Name) }
  }
  $out += @{ title = $w.Current.Name; class = $w.Current.ClassName; framework = $w.Current.FrameworkId; elements = $all.Count; types = $types; named = $named }
}
@{ running = $true; windows = $out } | ConvertTo-Json -Depth 5 -Compress
"""


def _ver(mod: str) -> str:
    try:
        m = importlib.import_module(mod)
        return str(getattr(m, "__version__", getattr(m, "version_string", "installed")))
    except Exception as e:
        return f"missing ({type(e).__name__})"


def uia_probe(timeout: int = 60) -> dict:
    if os.name != "nt":
        return {"skipped": "not Windows"}
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", UIA_PROBE], capture_output=True, text=True, timeout=timeout)
        return json.loads(p.stdout.strip() or "{}") if p.returncode == 0 else {"error": (p.stderr or "")[-400:]}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:300]}


def run(out: Path, app=None, timings: dict | None = None) -> dict:
    from . import __version__, rblink

    d = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "collide": __version__, "python": sys.version.split()[0], "platform": platform.platform(),
         "packages": {m: _ver(m) for m in ("mutagen", "numpy", "pyrekordbox")}, "ffmpeg": shutil.which("ffmpeg") or "", "data": str(out),
         "timings": timings or {}}
    edge = [Path(b) / "Microsoft" / "Edge" / "Application" / "msedge.exe" for b in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")) if b]
    d["edge"] = next((str(e) for e in edge if e.is_file()), "")
    d["rekordbox"] = rblink.install()
    d["rekordbox"]["running"] = rblink.running()
    d["snapshot"] = rblink.read_status(Path(out) / "rekordbox")
    if app is not None and app.lib.rb:
        h = rblink.health(app.lib.rb)
        d["library"] = {"tracks": len(app.tracks), "with_audio": sum(1 for t in app.tracks if t.file), "rekordbox_music": h["music"],
                        "rekordbox_missing_files": len(h["missing"]), "missing_examples": h["missing"][:5], "folders": h["folders"][:6]}
    t = time.time()
    d["ui_automation"] = uia_probe()
    d["timings"]["uia_probe_s"] = round(time.time() - t, 2)
    tmp = Path(out) / "diagnostics.tmp"
    tmp.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, Path(out) / "diagnostics.json")
    return d
