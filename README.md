# COLLIDE

A free, local companion to Rekordbox for DJs who play across genres. It listens to your own collection and helps
you decide **where to take the room next**: keep the groove, lift it, twist it into something else, or reset. You
audition the idea before committing, and it learns from what you mark good or bad.

**Status: alpha (0.11).** Windows-first, tested on one real library. The Rekordbox link is the most tested part. The
musical suggestions are being checked against real listening, which is what the Test page is for. See
[`docs/STATUS.md`](docs/STATUS.md) for what is verified and what is experimental.

## What it does

- **Reads Rekordbox, never writes to it.** It takes a verified read-only copy of your Rekordbox library (tracks,
  cues, ratings, beatgrids, play history) using [pyrekordbox](https://github.com/dylanljones/pyrekordbox), and keeps
  the last good copy.
- **Sends crates back as playlists.** You import the M3U8 in Rekordbox (File > Import > Playlist). It links to the
  tracks you already have, with no duplicates and no lost cues. Then export to USB as normal.
- **Flow / Lift / Twist / Reset.** Next-track ideas by intention, with reasons in words ("close in sound, more
  intense, 4/4 into broken · 3:4 pivot") rather than falsely precise scores.
- **Transition Lab.** Two tracks side by side with sections, a mixing plan, and a quick audition: tempo-matched
  with key lock, EQ, gain and a crossfader (the browser's own audio engine).
- **Test page.** Mark ideas good / bad / predictable / interesting, say why, record your own mix points, and export
  a Markdown report for a reviewer.
- **Library tools.** Files not yet in Rekordbox, duplicates (identical or same recording), quality checks,
  overlooked tracks that sound like your favourites, buy links for missing tracks.

## Install (Windows)

1. Install [Python 3.12](https://www.python.org/downloads/) (tick "Add python.exe to PATH") and [FFmpeg](https://www.gyan.dev/ffmpeg/builds/).
2. Download this repository and double-click `COLLIDE.bat`. On first run it installs `mutagen` and `numpy`,
   plus the optional `pyrekordbox` and `onnxruntime`, and makes a desktop shortcut.
3. Optional: in COLLIDE, click **Get style model** for sound similarity (see the licence note below).

Close Rekordbox for a while the first time: COLLIDE listens to your tracks in the background, at low priority, and
pauses whenever Rekordbox is open.

## Privacy and safety

- Runs on `127.0.0.1` only, with a per-session token on every change. Nothing is uploaded and there is no telemetry.
- Never writes to Rekordbox's database, never moves, deletes or overwrites music, never formats a drive. Moving
  tracks between folders is a separate, verified, reversible command (`python -m collide migrate plan|copy|verify`).
- Your data (analysis cache, marks, reports) stays in `Music\COLLIDE\Data` on your computer.

## Licences

COLLIDE's code is **GPL-2.0-or-later** (it imports mutagen, which is GPL). Details and every dependency are in
[`docs/LICENSING.md`](docs/LICENSING.md).

The optional style model, **Discogs-EffNet** by the Music Technology Group (Universitat Pompeu Fabra), is **not
included**. You fetch it yourself with the button, and it is checked against a fixed SHA-256. It is licensed for
**non-commercial use only**. COLLIDE works without it, with less accurate sound similarity.

## Research

What COLLIDE reuses, what was rejected and why, and the benchmarks: [`docs/RESEARCH.md`](docs/RESEARCH.md).

## Support

COLLIDE is free and will stay free. If it saves you time, you can support it through
[GitHub Sponsors](https://github.com/sponsors/gremlindj11-ship-it). Testing and listening reports are just as
valuable: open an issue with an exported report from the Test page.
