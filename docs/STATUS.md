# What is verified, what is experimental, what is only planned

Version 0.7. Honest labels.

**0.7 update:** the matching and intake were run, read-only, against a real folder (162 files, 389 requested tracks)
on Linux: 29 verified, 4 for review, 4 duplicates, every result read by hand. 63 automated tests pass. Still never run on
Windows: the launcher, the Microsoft Defender step (tested only with a stand-in for Defender's replies), the download-mark
reader and file locking are all untested on the real thing. The text below is 0.6's and still holds otherwise.

**Nothing here has been run on a real music library, on Windows, or imported into rekordbox.** It was built and tested
on Linux with generated audio and two real Spotify playlist exports (389 unique tracks). "Verified" below means: covered
by automated tests that pass (48 of them) and run end to end on that material. It does not mean proven on your machine.

## Verified by tests

| Capability | Tested on |
| --- | --- |
| **Strict intake:** only files that pass every check are copied to the verified library; low bitrate, upscaled, cut-short, undecodable and wrong-version files go to review instead | generated audio, including fake-lossless and truncated files |
| Approve / keep out for review items, recorded with the reason | tests; driven in a browser |
| Missing FFmpeg, failed decode or incomplete analysis never produces "verified" | tests |
| Persistent queue: repeat runs change nothing, crash recovery, retries with back-off, one worker at a time, duplicate events ignored, files still being written left alone | tests (the lock was exercised on Linux only) |
| Quality upgrades: a better copy replaces a worse one; the old copy is moved to Review, originals untouched | tests |
| Destination names: two tracks never share a file; an existing file in the library is never overwritten | tests |
| Version matching: two different named remixes are never accepted on length; ISRC matches first | tests |
| Same recording / different recording via acoustic fingerprint | generated audio only (see RESULTS.md) |
| SQLite store: transactions, integrity check on open, daily backups, restore from backup, refuses a newer database | tests |
| Damaged cache, analysis, Tricks or settings files are ignored or set aside, never crash and never overwritten blindly | tests |
| Trick times: negative, non-numeric, non-finite and past-the-end values are refused | tests |
| Uploads: identical names never overwrite; interrupted uploads are discarded | tests |
| Local server: refuses requests from other websites (token, Origin, Host checks) | tests |
| rekordbox export plan: nothing attached to a wrong version; ownership recorded; your own "COLLIDE" folder and "C> " cues left alone; dry run with warnings; result checked against the plan | tests on a stand-in collection |
| Progress against the requested tracks (verified / review / waiting / missing), review report, missing list | 389 real playlist tracks + generated audio |
| Everything listed as tested in 0.5 (playlists, levels, four scores, moves, Tricks, feed, Universe views, tempo/key analysis on generated audio) | as before |

## Experimental (works, unproven)

| Capability | Why it is not "verified" |
| --- | --- |
| The Windows workflow (launchers, folder watcher, file locking) | Written for Windows and never run on it. |
| Fake-quality detection on real music | Dark, lo-fi or old recordings will be flagged; it flagged COLLIDE's own synthetic test tracks. That is what review is for, but the false-positive rate on real music is unknown. |
| Acoustic fingerprint on real music | Thresholds were set on generated audio. Radio edit vs extended mix of the same song, remasters and pitch-shifted copies are untested. |
| rekordbox export | **Never imported into rekordbox. Never tried on CDJs.** |
| Audio analysis (tempo, key) on real music | Only benchmarked on generated audio. |
| "Sounds alike", Plot twist, Roulette, playbook, previews | As in 0.5. |
| Own beat grid (`intel/grid.py`) | Experimental. Against 35 Rekordbox grids: tempo 35, beat 31, bar line 25 (15 of 16 when it is sure). Fixed tempo only. |
| Marks (`intel/marks.py`) | Experimental. Run on 64 real tracks, not yet checked by ear. Not shown in the interface yet. |
| Bass map, BASS IN/OUT, bass swap (`intel/bass.py`) | Synthetic audio only. Never run on her tracks. |
| Edge line (`collide live`): phrase fill, glow before the line, timing word, two-basslines red | Run on a simulated blend on Linux only. Needs the deck reader (`live.ps1`, on her PC, not in the repo) to append to the set log. Never run on Windows or over Rekordbox. |
| After-set report (`collide report`) | Simulated set logs only. Cannot see EQ or effects, so a bass clash means both tracks had a bassline, not that she failed to cut one. |

## Planned (designed, not built)

- Moving Tricks, ratings and analysis from JSON files into the database (plan in ARCHITECTURE.md). The database holds the intake pipeline only.
- Recording / release / file as three separate tables. Today: wanted track, file, and fingerprint relation between files.
- Beat and phrase positions; cue points suggested from analysis.
- Wordplay, Call and response, Negative space, Double drop, Frankenstein, Ancestry, Mutation, Describe it; audible transition previews; Universe views by vocals and by surprise; guided exercises. **None of these advanced in 0.6**; the release went on intake and data safety. See EXPERIMENTS.md.
- A packaged desktop app.

## Not part of COLLIDE

Finding or downloading music. COLLIDE checks files that are already on your computer.
