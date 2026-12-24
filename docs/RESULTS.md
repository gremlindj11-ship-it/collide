# Results log

Every benchmark and experiment result goes here, with the date, including the bad ones.

## 2026-11-25: local audio analysis, first benchmark

**What was built:** tempo, key and a sound fingerprint from the audio itself, using only numpy and FFmpeg
(`collide/intel/analysis.py`). No machine-learning model and nothing to download, so it installs on Windows.
About 0.3 seconds per track here on a 50-second file; the middle four minutes of a full track are analysed.

**What it was tested on:** generated audio only. Drum patterns and chord loops written by code, so the right
answer is known exactly. This proves the maths works and shows how it fails. It is far easier than real music.
Reproduce with `python -m collide benchmark --librosa`.

### Tempo (64 generated drum loops, 70 to 180 BPM, every fourth with a wobbling tempo)

| Pattern | Loops | Within 1%, in COLLIDE's 88-176 range | Original tempo is the estimate or its listed alternative |
| --- | --- | --- | --- |
| four-on-the-floor | 16 | 100% | 100% |
| breakbeat | 16 | 100% | 100% |
| two-step (swung) | 16 | 100% | 100% |
| half-time | 16 | 100% | 100% |
| librosa's beat tracker, default settings, same audio | 64 | 33% (56% right or an octave out) | n/a |

- **Octaves.** The first version tried to work out whether a track was 87 or 174 from the audio and got it wrong on
  59% of loops. The research is blunt that this is unsolved and often ambiguous even to people, so COLLIDE now does
  what DJ software does: it reports every tempo inside one fixed range (88 to 176) and always lists the other octave.
  A 70 BPM track is therefore shown as 140, with 70 as the alternative. Half and double time are treated as mixable.
- **Confidence means something.** Mean 0.62 on loops it got right; 0.05 on beatless drones (highest 0.25). An earlier
  test with an unrealistically large tempo wobble failed 16 loops, and confidence on those was 0.02.
- **librosa's lower score** is with default settings on these loops and is not a general verdict on librosa.

### Key (96 generated chord loops: 24 keys, in tune and 25 cents sharp, with and without drums)

| Version | Chords only: exact | With drums: exact | Typical error |
| --- | --- | --- | --- |
| First attempt (plain chroma, Krumhansl profiles) | 71% | 36% on a separate 14-track mixed set | one step round the Camelot wheel (a fifth) |
| Current (each note scored by summing its own harmonics; tilt flattened; bass weighted) | 100% | 100% | none on this test |
| Same, Temperley profiles | 58% | 58% | relative major/minor |

- The first version was pulled a fifth sharp by overtones, exactly the error that would quietly spoil harmonic mixing.
  Scoring fundamentals fixed it on generated audio.
- **100% here is a warning, not a result.** It means this test is now too easy to tell us anything more.
  Real tracks have detuned samples, key changes, and sections with no clear key.

### What has NOT been measured

- Any real music. Accuracy on your library is unknown.
- Agreement with rekordbox. `python -m collide benchmark --xml collection.xml` compares COLLIDE's tempo and key with
  the values rekordbox holds for the same files. That is the benchmark that matters and it needs your collection.
- The public EDM test sets (GiantSteps tempo and key). The key set is a 2.1 GB download of Beatport excerpts; worth
  running once the rekordbox comparison is done.
- The sound fingerprint. It groups the generated tracks sensibly, which is weak evidence. Treat "sounds alike" as a hint.

### How this shows up in the app

- Where both exist, rekordbox's tempo and key are used ahead of COLLIDE's own, and disagreements are listed in the feed.
- The Confidence score is 80 for rekordbox values, 45 to 85 for COLLIDE's own listen depending on how clear the audio
  was, and at most 50 for Spotify's numbers. It never reaches 100.


## 0.6: recording fingerprint

Purpose: tell "the same recording in another encoding" from "a different recording with the same name".
Method: 32-bit sub-fingerprints from band-energy differences (after Haitsma and Kalker), three 16-second windows, compared by bit error rate with a small time search.

| Comparison (generated audio) | Bit error rate |
| --- | --- |
| WAV vs FLAC of it | 0.000 |
| WAV vs 128 kbps MP3 of it | 0.011 |
| WAV vs AAC of it | 0.045 |
| Same audio shifted 0.4 s | 0.078 |
| Same tempo and key, different pattern | 0.354 |
| A different track | 0.487 |

Decision rule: 0.25 or below is the same recording; 0.38 or above is different; in between is "unsure" and goes to review.
**Not measured:** real music, remasters, radio edit vs extended mix, pitched or time-stretched copies. The gap between 0.078 and 0.354 looks comfortable here and may not be on real tracks.

## 0.6: regression test report

48 automated tests, all passing (Linux, Python 3, FFmpeg present). `python -m unittest discover -s tests`.
Each row is a failure named in the 0.6 review and the test that now guards it.

| Failure | Test | Result |
| --- | --- | --- |
| Suspicious files entered the library | `test_only_verified_files_enter_the_library` | pass |
| Repeat imports duplicated or re-copied | `test_repeat_imports_change_nothing` | pass |
| Missing FFmpeg let files through | `test_missing_ffmpeg_never_verifies` | pass |
| Damaged audio accepted | `test_damaged_audio_fails_and_is_not_cached_as_fine` | pass |
| Existing filename blocked a quality upgrade | `test_better_copy_replaces_worse_without_losing_anything` | pass |
| Same name, different audio | `test_different_audio_for_the_same_track_goes_to_review` | pass |
| Two tracks sharing one destination file; ISRC matching | `test_colliding_names_never_share_a_destination` | pass |
| Overwriting a file already in the library | `test_a_file_already_in_the_library_folder_is_not_overwritten` | pass |
| Different remix accepted on length | `test_wrong_remix_of_the_same_length_is_rejected`, `test_two_named_remixes_are_never_accepted_on_length` | pass |
| Interrupted processing | `test_interrupted_processing_recovers` | pass |
| Concurrent events | `test_only_one_worker_and_shared_queue` | pass |
| Partially written files | `test_files_still_being_written_are_left_alone` | pass |
| Repeated errors | `test_unexpected_errors_are_retried_then_given_up` | pass |
| Corrupted database | `test_damaged_database_is_restored_from_backup`, `..._without_backup_starts_clean` | pass |
| Half-finished writes | `test_failed_transaction_writes_nothing` | pass |
| Corrupted caches and settings | `test_corrupted_caches_are_ignored_or_set_aside` | pass |
| Breaking an existing install | `test_earlier_install_keeps_working`, `test_newer_database_is_refused_not_downgraded` | pass |
| Invalid Trick times | `test_bad_trick_times_are_refused` | pass |
| Upload overwrite / interrupted upload | `test_uploads_never_overwrite_and_never_keep_partial_files` | pass |
| Cross-origin requests to the local server | `test_other_websites_cannot_drive_collide` | pass |
| Notes or cues on the wrong version in rekordbox | `test_wrong_version_in_rekordbox_gets_nothing_attached` | pass |
| Assuming "C> " cues and a COLLIDE folder are ours | `test_ownership_is_recorded_not_assumed` | pass |

What these tests do not show: behaviour on Windows (file locking, paths, a downloader holding a file open), on real
music, on large libraries (speed is unmeasured), or in rekordbox. A file-in-use on Windows should surface as a retry,
but that has not been observed.

## Own beat grid and marks (24 Dec 2026)

64 tracks from one DJ's library: 35 with a fixed-tempo Rekordbox grid, used as the reference, and 29 without one.

| Question | Result |
| --- | --- |
| Tempo within 0.05% of Rekordbox (double or half allowed) | 35 of 35 |
| Beat within 50 ms of Rekordbox | 31 of 35 (the other four sit about half a beat away) |
| Same bar line as Rekordbox | 25 of 35 |
| Same beat and bar line, when COLLIDE says it is sure of both | 15 of 16 |
| Tracks without a Rekordbox grid that get a beat | 26 of 29 |
| ... and are sure enough of the bar line to get marks | 10 of 29; the other 19 get no marks |
| Marks on a 4-bar line, never snapped there (chance 25%) | 138 of 218 |
| Marks on an 8-bar line (chance 12.5%) | 105 of 218 |

The last two rows count every candidate mark, including those hidden because the bar line is unsure. The bar rule was
chosen on these same 35 tracks, so expect it to do a little worse on new ones. Rekordbox's grid is the reference, not the
truth. Nobody has checked these marks by ear yet: that is the listening test.
