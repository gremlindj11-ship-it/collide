"""Command line. `python -m collide` on its own opens the app."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from .core import find_track, load_playlist, unique
from .output import safe_name, write_csv, write_m3u8, write_rekordbox_xml
from .setorder import order_rows, suggest_order, total_cost

def cmd_frozen_check(a) -> int:
    """Compare every file of the frozen version with the SHA-256 sums written when it was frozen."""
    import hashlib

    root = Path(a.dir)
    man = root / "FROZEN-MANIFEST.txt"
    if not man.is_file():
        print(f"No manifest at {man}")
        return 2
    bad = 0
    for line in man.read_text(encoding="utf-8").splitlines():
        parts = line.split("  ", 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            continue
        f = root / parts[1].strip().lstrip("./")
        if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != parts[0]:
            print("CHANGED or missing:", parts[1].strip())
            bad += 1
    print("Frozen version unchanged." if not bad else f"{bad} file(s) differ from the frozen baseline.")
    return 1 if bad else 0


def default_out() -> str:
    """Where COLLIDE keeps its own data. Not inside the program folder: in 0.6 the default 'COLLIDE' and the
    program's own 'collide' folder were the same place on Windows, so replacing the program could lose the data."""
    import os

    from . import __version__

    if "lab" in __version__:  # the lab never shares a data folder with the version being evaluated
        return os.environ.get("COLLIDE_HOME") or str(Path.home() / "Music" / "COLLIDE" / "Data-lab")
    return os.environ.get("COLLIDE_HOME") or str(Path.home() / "Music" / "COLLIDE" / "Data")


def lab_guard(out: str) -> None:
    """COLLIDE-lab refuses to run on the evaluation data folder, so experiments can never touch the listening tests."""
    from . import __version__

    frozen = Path.home() / "Music" / "COLLIDE" / "Data"
    if "lab" in __version__ and Path(out).resolve() == frozen.resolve():
        raise SystemExit("COLLIDE-lab will not use the evaluation data folder (Music\\COLLIDE\\Data). It uses Data-lab.")


DATA_FILES = ("collide.db", "config.json", "profile.json", "ratings.jsonl", "tricks.json", "intel.json", ".collide-cache.json")
DATA_DIRS = ("imports", "Mixes", "Playlists", "backups")

SINK = None  # the interface points this at its progress log while a job runs
LEVELS = ["flow", "blend", "collision", "chaos"]


def log(msg: str) -> None:
    if SINK:
        SINK(msg)
    else:
        print(msg, flush=True)


def _intake(a, copy=True):
    from .intake import Intake

    return Intake(Path(a.out), getattr(a, "playlists", None) or [], copy=copy, say=log)


def _summary(it) -> None:
    p = it.progress()
    log(f"\nRequested tracks: {p['requested']}   verified: {p['verified']}   awaiting your review: {p['review']}   waiting: {p['waiting']}   missing: {p['missing']}")
    f = p["files"]
    extra = [f"{f[k]} {label}" for k, label in (("unmatched", "not on your lists"), ("duplicate", "duplicates"), ("superseded", "superseded"), ("failed", "failed")) if f[k]]
    if extra:
        log("Other files: " + ", ".join(extra))
    if not p["ffmpeg"]:
        log("FFmpeg is not installed. Files cannot be verified without it; they stay 'waiting' until it is.")
    if p["queued"]:
        log(f"{p['queued']} files are still queued (being written, or waiting to be retried).")


def _process(it, paths) -> dict:
    n = it.enqueue(paths) if paths else it.scan()
    log(f"{n} new or changed files queued.")
    r = it.run()
    if r.get("busy"):
        log("Another COLLIDE is already working on this library. Your files are in the queue and it will pick them up.")
    return r


def _existing_music(it, a) -> None:
    """Folders named with --music are music you already keep: read where they are, and not sent through the
    Defender step that new arrivals get (they have been on this disk under real-time protection already)."""
    it.cfg["music"] = list(it.cfg.get("music", [])) + [str(Path(m).resolve()) for m in (a.music or [])]


def cmd_check(a) -> None:
    it = _intake(a, copy=False)
    _existing_music(it, a)
    _process(it, a.music or [])
    log(f"Review report: {it.write_reports()}")
    _summary(it)
    log("Nothing was copied. Run 'build' or 'intake' to fill the verified library.")


def _export(it, a, playlists) -> None:
    out = Path(a.out)
    files = it.verified_files()
    entry = lambda t: SimpleNamespace(dest=files[t.id]["file"] if t.id in files else "", track=t, file=SimpleNamespace(codec=files.get(t.id, {}).get("codec", "mp3")))
    exported = []
    for name, tracks in playlists:
        entries = [entry(t) for t in tracks]
        n = write_m3u8(out / "Playlists" / f"{safe_name(name)}.m3u8", entries)
        exported.append((name, entries))
        log(f"  {name}: {n}/{len(tracks)} verified tracks in the playlist")
        if getattr(a, "set_order", False):
            have = [t for t in unique(tracks) if t.id in files and t.bpm_eff]
            ordered = suggest_order(have, a.arc, a.window)
            oname = f"{name} (set order)"
            write_m3u8(out / "Playlists" / f"{safe_name(oname)}.m3u8", [entry(t) for t in ordered])
            write_csv(out / "Playlists" / f"{safe_name(oname)}.csv", order_rows(ordered))
            exported.append((oname, [entry(t) for t in ordered]))
    write_rekordbox_xml(out / "rekordbox.xml", exported)
    log(f"Playlists: {out / 'Playlists'}   rekordbox xml (untested in rekordbox): {out / 'rekordbox.xml'}")


def cmd_build(a) -> None:
    it = _intake(a)
    _existing_music(it, a)
    _process(it, a.music or [])
    it.copy_pending()
    playlists = [load_playlist(p) for p in it.playlist_files()]
    by_id = it.wanted
    _export(it, a, [(n, [by_id[t.id] for t in ts]) for n, ts in playlists])
    log(f"Review report: {it.write_reports()}")
    _summary(it)


def cmd_intake(a) -> None:
    it = _intake(a)
    _process(it, a.paths)
    it.copy_pending()
    it.write_reports()
    _summary(it)


def cmd_watch(a) -> None:
    it = _intake(a)
    log(f"Watching {it.incoming} every {a.every}s. Verified copies go to {it.library}; review items to {it.review}. Press Ctrl+C to stop.")
    last = None
    try:
        while True:
            it.sync_wanted()
            n = it.scan()
            r = it.run()
            if r.get("busy"):
                log("Another COLLIDE is working on this library; waiting.")
            elif n or r["processed"]:
                it.copy_pending()
                it.write_reports()
                p = it.progress()
                now = (p["verified"], p["review"], p["missing"])
                if now != last:
                    log(f"{time.strftime('%H:%M:%S')}  verified {p['verified']}/{p['requested']}   review {p['review']}   missing {p['missing']}")
                    last = now
            if a.once:
                break
            time.sleep(a.every)
    except KeyboardInterrupt:
        log("Stopped. Anything unfinished stays in the queue.")


def cmd_review(a) -> None:
    it = _intake(a)
    for i in a.approve or []:
        log(f"#{i}: {it.decide(i, True)}")
    for i in a.keep_out or []:
        log(f"#{i}: {it.decide(i, False)}")
    if a.approve:
        it.run()
        it.copy_pending()
    items = it.review_items()
    if not items:
        log("Nothing is waiting for your review.")
    for i in items:
        log(f"#{i['id']}  [{i['label']}]  {i['name']}  ({i['quality']}, {i['length']})\n      wanted: {i['track']}\n      why:    {'; '.join(i['why'])}")
    if items:
        log("\nApprove with:  python -m collide review --approve ID [ID ...]     Keep out with:  --keep-out ID [ID ...]")
    it.write_reports()
    _summary(it)


def cmd_status(a) -> None:
    it = _intake(a)
    _summary(it)
    for r in it.store.all("SELECT at, path, event, detail FROM history ORDER BY id DESC LIMIT ?", (a.history,)):
        log(f"  {time.strftime('%d %b %H:%M', time.localtime(r['at']))}  {r['event']:<14} {Path(r['path']).name}  {r['detail'][:90]}")


def cmd_adopt(a) -> None:
    """Copy an earlier COLLIDE's data into this version's data folder. Copies only; the old folder is left as it is.
    Does nothing if this version already has a database."""
    import shutil

    src, out = Path(a.source), Path(a.out)
    if (out / "collide.db").exists():
        log(f"Already set up: {out}")
        return
    if not (src / "collide.db").is_file() and not (src / "config.json").is_file():
        log(f"No earlier COLLIDE data found in {src}. Starting fresh in {out}.")
        return
    out.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in DATA_FILES:
        if (src / name).is_file():
            shutil.copy2(src / name, out / name)
            if name == "collide.db":  # its write-ahead files too, so nothing recent is lost; the old folder is only read
                for suffix in ("-wal", "-shm"):
                    if Path(str(src / name) + suffix).is_file():
                        shutil.copy2(str(src / name) + suffix, str(out / name) + suffix)
            copied.append(name)
    for name in DATA_DIRS:
        if (src / name).is_dir() and not (out / name).exists():
            shutil.copytree(src / name, out / name)
            copied.append(name + "/")
    log(f"Brought over from {src}: {', '.join(copied)}. The old folder was not changed.")


def cmd_missing(a) -> None:
    it = _intake(a, copy=False)
    rows = it.missing_rows()
    for r in rows[: a.limit or None]:
        log(f"{r['artist']} - {r['title']} ({r['version']}, {r['length']})  {r['links']['Bandcamp']}")
    log(f"{len(rows)} requested tracks have no file yet. Full list with links: {it.write_reports().with_name('missing.csv')}")
    ov = it.overlap()
    for pair, n in ov["pairs"].items():
        log(f"On both {pair}: {n} tracks")


def cmd_source(a) -> None:
    from .safety import SOURCES

    it = _intake(a, copy=False)
    if a.set:
        log(it.set_source(int(a.set[0]), a.set[1], " ".join(a.set[2:])))
        return
    rows = it.sources()
    for r in rows:
        log(f"{r['id']:>5}  {r['source']:<13} {r['origin'] or '-':<24} {r['name']}")
    log(f"{sum(1 for r in rows if r['source'] == 'unknown')} of {len(rows)} verified files have no recorded source. Set one with: source --set ID {'|'.join(SOURCES)} [note]")


def cmd_migrate(a) -> None:
    from . import migrate

    out = Path(a.out)
    if a.step == "plan":
        p = migrate.plan(out, a.src or migrate.DEFAULT_SRC, a.dest or migrate.DEFAULT_DEST)
        if p.get("error"):
            return log(p["error"])
        log(f"{len(p['tracks'])} Rekordbox tracks live in {p['src']}. Copies would go to {p['dest']}.")
        log(f"{sum(r['cues'] for r in p['tracks'])} cues and {sum(1 for r in p['tracks'] if r['rating'])} ratings ride along (kept by Rekordbox's track ID).")
        if p["same_name_twice"]:
            log(f"{p['same_name_twice']} share a file name with another track: relocate those one by one, not with Auto Relocate.")
        log(f"Plan saved in {out / 'migration'}. Nothing was copied. Next: python -m collide migrate copy")
    elif a.step == "copy":
        r = migrate.copy(out)
        log(f"{r['ok']} of {len(r['tracks'])} copied and verified. Originals untouched. Details: {out / 'migration' / 'migration-copy.json'}")
    else:
        r = migrate.verify(out)
        log(f"{r['ok']} of {r['of']} tracks point at their copy with cues and rating unchanged.")
        for t in r["tracks"]:
            if t["check"] != "ok":
                log(f"  {t['artist']} - {t['title']}: {t['check']}")


def cmd_folders(a) -> None:
    from .intake import save_settings, settings

    out = Path(a.out)
    cfg = settings(out)
    for key in ("incoming", "library", "review"):
        value = getattr(a, key)
        if value:
            p = Path(value).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            cfg[key] = str(p.resolve())
    if a.music:
        cfg["music"] = sorted(set(cfg.get("music", [])) | {str(Path(m).resolve()) for m in a.music})
    save_settings(out, cfg)
    log(f"Incoming:          {cfg['incoming']}\nVerified library:  {cfg['library']}\nReview:            {cfg['review']}\nAlso read (never changed): {', '.join(cfg['music']) or 'none'}")


def cmd_order(a) -> None:
    from .core import find_playlists

    out = Path(a.out)
    for p in find_playlists(a.playlists):
        name, tracks = load_playlist(p)
        uniq = list({t.id: t for t in tracks}.values())
        ordered = suggest_order(uniq, a.arc, a.window)
        dest = out / f"{safe_name(name)} - set order.csv"
        write_csv(dest, order_rows(ordered))
        before, after = total_cost(uniq) / max(len(uniq) - 1, 1), total_cost(ordered) / max(len(ordered) - 1, 1)
        log(f"{name}: {len(uniq)} tracks. Average transition roughness {before:.2f} -> {after:.2f} (lower is smoother). {dest}")


def cmd_lab(a) -> None:
    from . import lab
    from .library import assemble

    exps = lab.load_all()
    for name, why in lab.BROKEN.items():
        log(f"(move '{name}' failed to load and was skipped: {why})")
    if not a.name or a.name == "list":
        for e in exps.values():
            log(f"{e.name:<14} [{e.stage}] {e.description}\n{'':<14} args: {' '.join(p['name'] + '=...' for p in e.params)}")
        return
    if a.name not in exps:
        sys.exit(f"No move called '{a.name}'. Try: python -m collide lab list")
    tracks = [t for t in assemble(Path(a.out), a.playlists or []).tracks if t.bpm_eff]
    given = dict(x.split("=", 1) for x in a.arg if "=" in x)
    params = {}
    for p in exps[a.name].params:
        value = given.get(p["name"], p.get("default"))
        if p["type"] == "track":
            if not value and p.get("optional"):
                continue
            value = find_track(tracks, value or "")
            if not value:
                sys.exit(f"Could not find a track for '{p['name']}'. Pass --arg {p['name']}=\"artist title\".")
        elif p["type"] == "int":
            value = int(value)
        params[p["name"]] = value
    result = lab.run(a.name, tracks, params, a.level)
    if "error" in result:
        sys.exit(result["error"])
    log(result["summary"])
    rows = [{c: r.get(c, "") for c in result["columns"]} for r in result["rows"]]
    for i, r in enumerate(rows, 1):
        log(f"  {i:>2}. " + "  |  ".join(str(v) for v in r.values() if v != ""))
    write_csv(Path(a.out) / f"lab - {a.name}.csv", rows)


def cmd_rekordbox(a) -> None:
    from . import rekordbox as rb
    from . import tricks as tk
    from .library import assemble
    from .store import Store

    out = Path(a.out)
    lib = assemble(out, a.playlists or [])
    store = Store(out)
    plan, tree, _ = rb.make_plan(Path(a.xml), lib.playlists, [t for t in lib.tracks if t.bpm_eff], a.profile, tricks=tk.load(out), owned=rb.load_owned(store))
    log(f"Profile: {rb.PROFILES[a.profile]['label']}")
    log(f"Your rekordbox collection: {plan.collection_size} tracks. Matched {plan.matched} of {len(lib.tracks)} COLLIDE tracks.")
    log(f"Would add a note to the comment of {len(plan.comments)} tracks, {len(plan.cues)} memory cues from your Tricks, and {len(plan.playlists)} playlists in a '{plan.folder}' folder.")
    for w in plan.warnings:
        log(f"  WARNING: {w}")
    for _, name, old, new in plan.comments[:5]:
        log(f"  {name}\n      was: {old or '(empty)'}\n      now: {new}")
    write_csv(out / "rekordbox-preview.csv", [{"Track": n, "Comment now": o, "Comment after": w} for _, n, o, w in plan.comments]
              + [{"Track": f"NEW PLAYLIST: {n}", "Comment now": "", "Comment after": f"{len(ids)} tracks"} for n, ids in plan.playlists]
              + [{"Track": f"WARNING", "Comment now": "", "Comment after": w} for w in plan.warnings])
    log(f"Full preview: {out / 'rekordbox-preview.csv'}")
    if not a.apply:
        log("\nDry run. Nothing was written. Add --apply to create the file for rekordbox.")
        return
    dest = out / "rekordbox-collide.xml"
    rb.apply_plan(plan, tree, dest)
    problems = rb.verify(Path(a.xml), dest, plan)
    if problems:
        dest.unlink()
        sys.exit("Stopped: the safety check found unexpected changes, so no file was kept:\n  " + "\n  ".join(problems[:10]))
    rb.save_owned(store, plan)
    log(f"\nWritten: {dest}  (your original export is unchanged; safety check passed)")
    log("This has NOT been tested in rekordbox or on CDJs. Back up your library first, then import and check a few tracks.")


def cmd_pack(a) -> None:
    from . import gig
    from .library import assemble
    from .setorder import Equipment

    out = Path(a.out)
    lib = assemble(out, a.playlists or [])
    match = [(n, t) for n, t in lib.playlists if a.set.lower() in n.lower()]
    if not match:
        sys.exit(f"No playlist matching '{a.set}'. You have: " + ", ".join(n for n, _ in lib.playlists))
    name, pl = match[0]
    ordered = suggest_order([t for t in unique(pl) if t.bpm_eff], a.arc, a.window)
    files = {t.id: t.file for t in lib.tracks if t.file}
    target = Path(a.to) if a.to else None
    checks = gig.readiness(ordered, files, lib.status, target)
    for c in checks:
        log(f"  [{ {'bad': 'FIX', 'warn': 'CHECK', 'ok': 'OK'}[c['level']] }] {c['text']}")
    if not target:
        log("\nCheck only. Add --to <folder or USB drive> to copy the set there.")
        return
    if any(c["level"] == "bad" for c in checks) and not a.force:
        sys.exit("\nNot packed because of the FIX items above. Add --force to pack what is there anyway.")
    try:
        kit = Equipment.from_dict(json.loads((out / "profile.json").read_text(encoding="utf-8")))
    except Exception:
        kit = Equipment()
    dest, copied = gig.pack(name, ordered, files, target, a.level, kit)
    log(f"\nPacked {copied} tracks, a playlist and a gig sheet into {dest}")
    log("For club players (CDJs), still do the final export from rekordbox so the drive gets its player database.")


def cmd_analyse(a) -> None:
    from .library import analyse_library, assemble

    out = Path(a.out)
    lib = assemble(out, a.playlists or [])
    log(f"{len(lib.tracks)} tracks, {sum(1 for t in lib.tracks if t.file)} with an audio file.")
    n = analyse_library(lib, log)
    lib = assemble(out, a.playlists or [])
    log(f"Listened to {n} new tracks. {lib.analysed} analysed in total.")


def cmd_benchmark(a) -> None:
    from .intel import benchmark

    if a.xml:
        import shutil

        from .library import assemble

        out = Path(a.out)
        (out / "imports").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(a.xml, out / "imports" / "rekordbox.xml")
        lib = assemble(out)
        pairs: dict = {}
        for d in lib.disagreements:
            pairs.setdefault(d["id"], ({}, {}))
            pairs[d["id"]][0][d["what"]] = d["rekordbox"]
            pairs[d["id"]][1][d["what"]] = d["collide"]
        if not pairs:
            sys.exit("No tracks have both rekordbox values and COLLIDE's analysis. Run 'analyse' after importing your collection.")
        log(benchmark.against_rekordbox(list(pairs.values())))
        return
    log("Running the synthetic benchmark (generated drum and chord loops with known answers) ...")
    log(benchmark.summarise(benchmark.synthetic(use_librosa=a.librosa)))
    log("\nSynthetic audio is far easier than real music. Use --xml with your rekordbox collection for the test that matters.")


def cmd_ui(a) -> None:
    from .ui import serve

    lab_guard(a.out)
    serve(a.playlists or [], Path(a.out), a.port, not a.no_browser)


def main(argv=None) -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="collide", description="COLLIDE: prepare, play and explore your DJ library. Local and free.")
    sub = ap.add_subparsers(dest="cmd")

    def base(p, playlists=True):
        if playlists:
            p.add_argument("--playlists", nargs="*", help="Exportify CSVs or a folder of them (optional if you dropped them into the app)")
        p.add_argument("--out", default=default_out(), help="COLLIDE's own data folder (default: Music\\COLLIDE\\Data in your home folder, or %%COLLIDE_HOME%%)")

    def order_opts(p):
        p.add_argument("--arc", choices=["peak", "rise", "keep"], default="peak")
        p.add_argument("--window", type=int, default=8)

    p = sub.add_parser("ui", aliases=["open"], help="open COLLIDE in your browser")
    base(p)
    p.add_argument("--port", type=int, default=8737)
    p.add_argument("--no-browser", action="store_true")
    p.set_defaults(fn=cmd_ui)

    p = sub.add_parser("adopt", help="bring over the data of an earlier COLLIDE (copies; changes nothing in the old folder)")
    base(p, playlists=False)
    p.add_argument("source")
    p.set_defaults(fn=cmd_adopt)

    p = sub.add_parser("missing", help="requested tracks with no file yet, with shop links, and playlist overlap")
    base(p)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_missing)

    p = sub.add_parser("source", help="where each verified file came from; --set ID purchased|artist|open-licence|own [note]")
    base(p)
    p.add_argument("--set", nargs="+", metavar="ARG")
    p.set_defaults(fn=cmd_source)

    p = sub.add_parser("frozen-check", help="confirm the frozen evaluation version (COLLIDE-0.11) has not changed")
    p.add_argument("--dir", default=str(Path(__file__).resolve().parents[2] / "COLLIDE-0.11"))
    p.set_defaults(fn=cmd_frozen_check)

    p = sub.add_parser("migrate", help="move tracks out of another folder safely: plan, copy (verified), then verify after Rekordbox relocates")
    base(p, playlists=False)
    p.add_argument("step", choices=["plan", "copy", "verify"])
    p.add_argument("--src")
    p.add_argument("--dest")
    p.set_defaults(fn=cmd_migrate)

    p = sub.add_parser("folders", help="set the Incoming, verified library and Review folders")
    base(p, playlists=False)
    for key, text in (("incoming", "where new audio lands"), ("library", "the verified library rekordbox reads"), ("review", "where review copies and reports go")):
        p.add_argument(f"--{key}", help=text)
    p.add_argument("--music", nargs="*", help="existing music folders to read as well (never changed)")
    p.set_defaults(fn=cmd_folders)

    p = sub.add_parser("intake", help="check new files now: a file, a folder, or the Incoming folder if none is given")
    base(p)
    p.add_argument("paths", nargs="*")
    p.set_defaults(fn=cmd_intake)

    p = sub.add_parser("watch", help="keep watching the Incoming folder and check files as they arrive")
    base(p)
    p.add_argument("--every", type=int, default=20, help="seconds between looks (default 20)")
    p.add_argument("--once", action="store_true", help="look once and exit")
    p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("review", help="list files needing your decision; approve or keep them out")
    base(p)
    p.add_argument("--approve", nargs="*", type=int, metavar="ID")
    p.add_argument("--keep-out", nargs="*", type=int, metavar="ID")
    p.set_defaults(fn=cmd_review)

    p = sub.add_parser("status", help="how many requested tracks are verified, in review or missing, plus recent history")
    base(p)
    p.add_argument("--history", type=int, default=15)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("check", help="check a music folder against your playlists; copies nothing")
    base(p)
    p.add_argument("--music", nargs="*")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("build", help="check, copy verified files into the library and export playlists")
    base(p)
    p.add_argument("--music", nargs="*")
    p.add_argument("--set-order", action="store_true")
    order_opts(p)
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("order", help="suggest a mixing order for playlists (no audio needed)")
    p.add_argument("--playlists", nargs="+", required=True)
    p.add_argument("--out", default=default_out())
    order_opts(p)
    p.set_defaults(fn=cmd_order)

    p = sub.add_parser("lab", help="run a move, e.g. lab wormhole --arg start=\"...\" --arg end=\"...\"")
    p.add_argument("name", nargs="?", default="list")
    base(p)
    p.add_argument("--arg", action="append", default=[])
    p.add_argument("--level", choices=LEVELS, default="blend")
    p.set_defaults(fn=cmd_lab)

    p = sub.add_parser("rekordbox", help="dry-run (and optionally write) notes, playlists and Trick cues for rekordbox")
    base(p)
    p.add_argument("--xml", required=True)
    p.add_argument("--profile", choices=["simple", "performance", "experimental"], default="simple")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_rekordbox)

    p = sub.add_parser("pack", help="check a set is gig-ready and copy it to a folder or USB drive")
    base(p)
    p.add_argument("--set", required=True)
    p.add_argument("--to")
    p.add_argument("--level", choices=LEVELS, default="blend")
    p.add_argument("--force", action="store_true")
    order_opts(p)
    p.set_defaults(fn=cmd_pack)

    p = sub.add_parser("analyse", help="listen to every linked file: tempo, key and a sound fingerprint")
    base(p)
    p.set_defaults(fn=cmd_analyse)

    p = sub.add_parser("benchmark", help="measure how accurate the audio analysis is")
    p.add_argument("--xml")
    p.add_argument("--librosa", action="store_true")
    p.add_argument("--out", default=default_out())
    p.set_defaults(fn=cmd_benchmark)

    a = ap.parse_args(argv if argv is not None else (sys.argv[1:] or ["ui"]))
    if not getattr(a, "fn", None):
        a = ap.parse_args(["ui"])
    a.fn(a)
