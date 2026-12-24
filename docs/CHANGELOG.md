# Changelog

## Unreleased (branch marks-you-can-trust, on top of aim-assist-bass)

### Maps for tracks Rekordbox never analysed, and marks that are measured (experimental, not yet checked by ear)
- New `collide/intel/grid.py`: finds a fixed tempo, the beat and the bar line by itself. A track with neither a Rekordbox grid nor a tempo used to get no map at all. When no steady beat is found, a tempo written in the file still gives a rough map as before, marked low confidence and with no marks; without one the track is refused.
- New `collide/intel/marks.py`: **bass out, bass in, drop, mix out**, taken from the low end leaving and returning, plus **mix in**. No "build" mark. No marks at all when the bar line is unsure.
- `rhythm.analyse` now also returns `marks`, `marks_note`, `grid_conf` and `bar_conf`. The older `sections`, `drop`, `mix_in` and `mix_out` values are unchanged, so the frozen recommender (`pair.py`) scores tracks with a Rekordbox grid as before.
- `rhythm.VERSION` is 3, so every track is listened to once more in the background.

## Unreleased (branch aim-assist-bass)

### Bass swap (experimental, not yet measured on real tracks)
- New `collide/intel/bass.py`: a bar-by-bar bassline map (low end held between the beats, not just on them), voted per 4-bar phrase, with a confidence. No genre rule: rolling, acid, sub and kick-less breaks all count; a kick alone does not.
- **BASS IN / BASS OUT** moments per track, for memory cues on Rekordbox's own waveform. No cue when the map is unsure.
- **Swap** for an A-to-B blend: the bars where both basslines would sound together and the phrase line to swap on. Separate from the frozen recommender (`pair.py` is unchanged).
- Tests in `tests/test_bass.py` on synthetic audio (rolling, acid, sub break, half-time, no grid, no bass, bass throughout).

### Live help and after-set report (experimental, not yet run with Rekordbox)
- **Set log** (`collide/live/setlog.py`): the deck reader appends one JSON line per reading (deck, title, artist, elapsed, BPM). Plays and transitions come from where each deck's time moves. One source for live help and the report.
- **Timing verdict** (`live/judge.py`): when B comes in, how far its bar line landed from A's: PERFECT (quarter beat), GOOD (half), EARLY or LATE, and whether both were on an 8-bar phrase line. Uses Rekordbox's own beatgrids; says so when it had to estimate.
- **Edge line** (`collide live`): one 4 px line on the screen edge over Rekordbox. The phrase fills as A plays; the line brightens over the last 4 bars when the next track is waiting; one word for 4 seconds after B comes in; red with TWO BASSLINES while both basslines play. Levels: FLOW/BLEND show everything, COLLISION drops the phrase fill, CHAOS only the bass warning. Click hides it for a minute, right-click closes. `--simulate` plays a made-up blend.
- **After-set report** (`collide report LOG`): per transition the timing word, phrase, blend length, tempo gap, bars with two basslines, and one tip. Markdown beside the log, made on this computer.

## 0.11.0 (26 Nov 2026)

### Listening tests (new Test page: the Test button in the top bar)
- Pick a seed track (or Random) and see the top 3 ideas for **Flow, Lift, Twist and Reset** side by side, each with its reasons in words.
- **▶ B** plays the idea from its suggested mix-in. **▶ Blend** plays A from 8 bars before its mix-out, then brings B in on its mix-in, tempo-matched with key lock, and crossfades over 16 bars.
- Mark each idea **good / bad / predictable / interesting** and say why in a line. **A out = now** and **B in = now** record where *you* would mix, which the report compares with COLLIDE's points.
- **Tempo tests** pick pairs from your library related by half-time, double-time or 3:4. **Cross-genre tests** pick pairs that sound different but still blend.
- **Export report**: a Markdown file with a reviewer prompt, a summary per intention, and every test with track names, readings (BPM, key, styles, 4/4↔broken, energy, drums, bass), what COLLIDE said, its plan, your marks, your note and both sets of mix points. It is saved in the data folder's `reports\` and downloaded. Nothing is sent anywhere.
- **Blind test**: pick a seed and a goal (Flow/Lift/Twist/Reset). COLLIDE's picks are shuffled with three baselines: BPM + key only; sounds most alike; a Rekordbox-style rule (shared genre tag, BPM within 6%, compatible key). No reasons are shown while you mark. The report then reveals each idea's source and the good-rate per source. (Rekordbox's own Related Tracks cannot be queried from outside, so it is approximated by that rule.)
- **What changes**: each idea shows energy (kept / raised / lowered), rhythm (same family / transformed), sound (kept / related / new) and tempo, here and in Compare.
- Good / bad marks also teach the taste model.
- Overlooked now only counts forgotten tracks that sound related to your favourites (style model), not just tempo and key matches.


## 0.10.0 (26 Nov 2026)

Research first: see `docs/RESEARCH.md` for sources, licences, benchmarks on your library and what was rejected.

### Listening: a trained style model instead of home-made guesses
- **Discogs-EffNet** (Music Technology Group, Essentia models) runs offline through ONNX Runtime, on 2 CPU threads, about 2.7 s per track. Per track: 400 Discogs styles, a 4/4-vs-broken reading and a sound embedding for similarity. Cached per file in `styles.json`. It pauses while Rekordbox is open, like the rhythm pass.
- **Measured on your music:** separating four-to-the-floor from broken/Latin/hip-hop tracks (labelled from your Rekordbox genres), the model's family reading scores AUC 0.94. COLLIDE 0.9's kick test scored 0.73, and a percussive-separation prototype scored 0.49, so that prototype was dropped. Styles matched your tags well (Salsa → Salsa/Son Montuno, Jungle → Jungle/DnB).
- The model input is checked against Essentia's own implementation (mean difference 0.0015). Essentia's filterbank ships as numbers, so no Essentia install is needed on Windows.
- The rigid "feel" labels are gone. You now see "4/4 ↔ broken" as a continuous reading, plus styles ("sounds like UK Garage, Bassline").
- Swing readings at 95+ are ignored: they meant the 16th-note grid had failed, not that the track swings.
- **The model is not shipped.** Use the "Get style model" button by the listened counter. It fetches 18 MB once, checks a fixed SHA-256 and rejects anything else. The licence is CC BY-NC-SA 4.0, which allows personal, non-commercial use. `onnxruntime` (Microsoft, MIT licence) is installed by the launcher; if it fails, COLLIDE runs without it.

### Where do you want to take the room?
- Next has **Flow / Lift / Twist / Reset** (Alt+1–4) alongside Easy / Creative / Yours. Intentions look across your whole library, compared with your library's own spread of energy, drums and bass.
- Reasons come in words ("close in sound, more intense, 4/4 into broken · 3:4 pivot"). The numbers are still there, in a tooltip. Flow shows nothing rather than a fake match when nothing you own sounds close.
- "Cross-genre" now means the tracks sound different, judged by the embedding, not by different tag text.

### Overlooked
- Forgotten tracks now have to sound related to your favourites (style model), not just share tempo and key with them.

### Transition Lab (Compare)
- **▶ Both** plays A, then starts B on its mix-in phrase as A reaches its mix-out, tempo-matched with key lock. This uses the browser's own time-stretch, and the alignment is phrase-level, not sample-accurate.
- **▶ Blend** does the same, then crossfades over 16 bars.
- Per deck: gain and 3-band EQ (low 200 Hz, mid 1 kHz, high 4 kHz). Deck B also has a tempo nudge (±8%) and a key-lock switch. There is an equal-power crossfader and a reset button. All of this uses the browser's Web Audio engine; no custom DSP.
- Each deck shows the styles it sounds like, and the plan says which intentions the pair fits.

### Unchanged
- The Rekordbox link (read-only copies, M3U8 sends, update guard), library, crates and migration tools are untouched. Tests: 94 pass (79 from 0.9, 15 new).

### Rollback
0.9 is untouched in `Downloads\COLLIDE\COLLIDE-0.9`. To go back, double-click its `COLLIDE.bat`; the desktop shortcut then points at 0.9 again. 0.10 only adds files to the data folder (`styles.json`, `models\`), and 0.9 ignores them. Delete them to remove all trace.


## 0.9.0 (26 Nov 2026)

### Listening (experimental)
- **Bar-aligned rhythm analysis** (`collide/intel/rhythm.py`) on **Rekordbox's own beatgrid**, read from its analysis files (read only). Per track: drum density, kick-on-every-beat, syncopation, swing, bassline presence, energy curve, sections (intro / build / main / break / outro) and mix-in / mix-out / drop times. About 1 s per track. Without a Rekordbox grid, beats are estimated and marked so.
- Libraries checked first: Essentia has no Windows wheels; the accurate beat trackers (madmom, Beat This!, BeatNet) need PyTorch or do not install on Python 3.12; librosa would add numba for features COLLIDE already computes. Rekordbox's grid is better than any of them would be here, so COLLIDE reuses it.
- Measured honestly: on generated drum loops with known answers the readings are right (tests). On your music they are plausible but unvalidated; some deep tech reads as "broken", which may be wrong.
- **Background listening** at lowest priority, one track at a time, cached per file, **paused while Rekordbox is open** (click the status to override or pause).

### Transitions
- **Compare** (A/B): both waveforms with sections and mix points, the rhythm side by side, a mixing plan with times (where to bring B in, how long to overlap, when to swap basslines, an alternative over B's break), preview A from its mix-out, B from its mix-in, and a rough blend (tempo-matched, not beat-matched).
- Separate **ease** and **creative** scores and a kind: smooth / workable / creative / risky. Tempo pivots (half, double, 3:4) and feel changes count as creative, not as mistakes.
- Next can be sorted Easy / Creative / Yours.

### Your taste
- Mark a pair **Works for me** (G) or **Not for me** (X). A small, explainable model learns which features you like once there are 8 marks; Rekordbox history pairs count as weak evidence. Its weight grows with more marks.
- **Overlooked**: Rekordbox tracks never played and on no playlist, ranked by how many of your favourites they mix easily with.

### Library
- **New: not in Rekordbox**: files in Rekordbox's own folders that Rekordbox does not have, with copies of tracks it already has hidden (identical bytes, or same title and length). One button writes them as a playlist; importing it in Rekordbox adds them where they are.
- Missing tracks show Bandcamp / Beatport / SoundCloud / Juno links in the Next panel.
- Recordings of your sets (Rekordbox's Recording folder) are kept out of the track list.

### Keys (found on your laptop)
- Rekordbox's key analysis is switched off in your Preferences (`enableKeyAnalysis = 0`): 127 of 150 tracks have no key. **Best fix is Rekordbox's own: Preferences > Analysis > tick KEY, then re-analyse the collection.** COLLIDE fills gaps from its own listen (marked "COLLIDE's own listen", lower confidence) only where Rekordbox has nothing.
- Open Key notation ("9m", "1d") from tagged files is now understood.
- Same-key blends between two scenes are labelled "easy + fresh", not "creative".

### Reliability
- pyrekordbox pinned to 0.5.x; the Rekordbox version that was last read successfully is recorded, and a failure after an update says so and keeps the last good copy.
- The desktop shortcut always points at the newest launcher you ran.

## 0.8.0, second build (26 Nov 2026, afternoon) - run on the Windows laptop

### Verified on Windows (by launching it there)
- Launcher installs the Rekordbox reader (pyrekordbox 0.5.0 + SQLCipher wheels), creates the **desktop shortcut** (`COLLIDE.lnk` on the desktop, starts minimised), opens the app in its own Edge window. First start 13 s, then 3.6 s.
- Rekordbox snapshot from the live database while Rekordbox was open: 150 tracks, 34 cues, 20 histories.
- New workspace through the real server: sources, sorting, search, keyboard selection, audio preview + waveform, suggestions, crate, Order, Send (wrote a real .m3u8), compact sidebar.
- UI Automation probe: Rekordbox's window is JUCE; 378 elements exposed with names (buttons, panes, deck text). See the private integration test notes (not published).

### Fixed (found on Windows)
- Snapshot failed with "Access is denied": the database copy was still held open when renamed. Now closed and released first, with retries.
- 0.8 silently shared port 8737 with a running 0.7 (Windows allows that by default). Now takes the next free port.
- pyrekordbox 0.5 renamed its main class; both names work.
- Rekordbox streaming entries (Spotify) were counted as missing files.
- Title column vanished in a narrow window; low-priority columns now drop out instead.

### Added
- **New main workspace** (`/`): dense sortable table, sources panel (library, Rekordbox, its playlists, play histories, Spotify playlists, not-in-Rekordbox, no-file-yet), instant search (`8A`, `120-128`), persistent preview player with waveform, Next and Crate panel, keyboard shortcuts, resizable panels, drop files from Explorer/Rekordbox to find them. The previous interface is under **More**.
- **Sidebar**: the same app in a narrow window.
- `collide migrate plan|copy|verify` for moving tracks out of another folder.
- `diagnostics.json` written at every start: versions, timings, Rekordbox status, UI Automation probe.

## 0.8.0 (26 Nov 2026)

### Rekordbox link (new, `collide/rblink.py`)
- Reads Rekordbox's library directly, read-only, from a checked copy of `master.db` (journals included). A copy that is torn or will not open is discarded and the last good snapshot stays in use; the one before it is kept as `previous`. Needs the optional `pyrekordbox` package, which the launcher installs; without it COLLIDE uses the XML export as before.
- Every Rekordbox track appears in COLLIDE at the path Rekordbox already uses. Nothing is copied.
- Status in Prepare: version, open or closed, when the library last changed, when it was last read, tracks, cues, ratings, missing files, which folders the files live in.
- **Send to Rekordbox** writes `.m3u8` playlists (paths only) into one stable folder, `Music\COLLIDE\Rekordbox link`. Unchanged playlists are not rewritten.
- Play histories are read as "played together" counts and shown as reminders. They are not used to rank anything.
- Library changes are noticed while COLLIDE is open and a new snapshot is taken.

### Also
- **Fixed:** files dropped seconds before pressing the button were silently left for later and the summary said nothing was found.
- Pack for the gig is in the app: drive format (FAT32 / exFAT / other), free space, files CDJs cannot play, then copy and read back every file. Never formats.
- Quality notes that do not block a file: high-quality VBR is no longer called "below 320"; clipping (lossless only); long digital silence.
- Buy plan: releases that cover several missing tracks, and labels you keep returning to.
- Opens in its own window (Edge app mode) when Edge is installed; "Open compact sidebar" gives a narrow booth view.
- 73 automated tests, including the whole journey through the real local server.

### Not tested on Windows by automated tests
The launcher, Edge window, drive detection, Defender step. Integration test notes are kept private (they list a personal library).

## 0.7.0 (26 Nov 2026)

First version run against a real library (162 files in `Music\rekordbox`, read-only, on a Linux copy of the code).

### Fixed (each has a regression test in `tests/test_v07.py`)
- **Tracks with "feat." in the artist tag were never matched.** The search text was cut off at "feat", losing the title. Found on *Blundetto feat. Chico Mann - Tengo Fe*.
- **"(Original)" was treated as part of the title**, so *Somethin' Here (Original)* did not match *Somethin' Here*.
- **A sequel number was ignored**: *NIGHT DRIVE* scored 0.96 against *NIGHT DRIVE 2*. A number at the end of a title now makes it a different track.
- **COLLIDE's data lived inside the program folder.** On Windows the default data folder `COLLIDE` and the program's `collide` folder are the same place, so replacing the program could delete the database. Data now defaults to `Music\COLLIDE\Data` (or `%COLLIDE_HOME%`).
- **CSV reports could carry spreadsheet formulas** from track titles or file names starting with `= + - @`.

### Added
- **Possible matches for badly tagged files.** Same length (within 2 s) and most of the words present: offered in review with the reason, never accepted on its own.
- **Safety checks before any decoder opens a file** (`collide/safety.py`): disguised names (`track.exe.mp3`, hidden direction characters), links, and contents that are not the audio type the name claims. Programs and archives in Incoming are listed as Blocked and never opened or deleted.
- **Microsoft Defender step for new arrivals (Windows):** real-time protection must be confirmed on and a scan of the file must come back clean. If either cannot be confirmed the file waits; it is never called verified.
- **Where files came from:** a source per verified file (bought, from the artist, open licence, your own), stored against the file's contents. Windows' download mark is recorded when present.
- **Still missing list in the app** with Bandcamp, Beatport and Juno search links, a filter, and playlist overlap.
- **Batch review:** tick several, approve or keep out together.
- **Built-in watcher** with a pause/resume button; the setting survives a restart. `COLLIDE-watch.bat` is gone.
- **One launcher.** `COLLIDE.bat` installs what is missing, brings over 0.6's data once, and opens the app. `COLLIDE-setup.bat` is gone.
- Commands: `adopt`, `missing`, `source`.
- Database schema 2 (adds `provenance`). The database is copied to `Data\backups\...before-schema-2.db` before the change.

### Not changed
Explore, Play, set order, Tricks, rekordbox export, audio analysis.

## Going back to 0.6

Nothing in 0.6 was modified. `Downloads\COLLIDE\COLLIDE-0.6` still holds its program and its own data.
1. Close COLLIDE 0.7.
2. Double-click `COLLIDE.bat` inside `COLLIDE-0.6`.

0.7's data is separate (`Music\COLLIDE\Data`); delete that folder only if you want 0.7 to start again from 0.6's data.
A 0.7 database cannot be opened by 0.6 (it refuses and changes nothing). To downgrade the 0.7 data itself, copy
`Data\backups\collide-...-before-schema-2.db` over `Data\collide.db`.
