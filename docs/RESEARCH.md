# COLLIDE research register

What COLLIDE reuses, what it rejected and why, and what has actually been measured on your music.
Three kinds of claim are kept apart: **measured** (a number from your tracks), **experimental** (COLLIDE's own reading, not
checked against your ears) and **taste** (yours, learned from your marks).

Last updated: 26 Nov 2026, COLLIDE 0.10.

## Benchmarks on your library (Rekordbox snapshot, 26 Nov 2026)

| What | How it was measured | Result |
|---|---|---|
| Style model input matches Essentia's | COLLIDE's mel front end vs Essentia's own `TensorflowInputMusiCNN`, 30 s of a real track | mean abs difference 0.0015 (values run 0 to ~4) |
| Styles make sense | Top styles on 14 tracks vs their Rekordbox genre, read by hand | 14/14 plausible (Salsa → Salsa/Son Montuno, Jungle → Jungle/DnB, Latin House → Latin/Deep House) |
| Style words match Rekordbox genre words | 53 tracks with a real genre tag: does a top-5 style share a word with the tag | 23/53. A weak test: tags are free text ("Dance", "Electro/Dance") |
| 4/4 vs broken: COLLIDE 0.9 kick test | AUC vs Rekordbox genres (11 four-to-the-floor, 10 broken/Latin/hip-hop) | 0.73 |
| 4/4 vs broken: HPSS kick prototype (Fitzgerald 2010 median filtering) | same tracks | 0.49 (no better than chance) → rejected |
| **4/4 vs broken: Discogs-EffNet style family** | same 21 tracks (28 with all labels) | **0.94** (0.94 on 28) → adopted |
| Sound-alike neighbours | nearest by embedding, read by hand | jungle ↔ jungle; tracks by the same garage producer find each other; deep tech clusters |
| Swing estimate | spread over 66 tracks | median 0; 6 tracks at a saturated 100 → treated as unreliable, ≥95 ignored |
| Style model speed | 116 tracks, laptop-class CPU, 2 threads | ~2.7 s per track (first 5 minutes of audio) |

Caveats: 21–28 labelled tracks is a small sample; the labels are Rekordbox genre tags, not ground truth. These numbers show
the model is far better than COLLIDE's own kick test. They do not prove it is right for every track.

## Adopted

| Component | Use in COLLIDE | Licence | Windows | Cost | Source |
|---|---|---|---|---|---|
| Rekordbox beatgrid (PQTZ), cues, ratings, history | beats, downbeats, library | yours | native | none | read via pyrekordbox from a copy |
| pyrekordbox 0.5 | read master.db (copy) and ANLZ files | MIT | pip wheel | tiny | github.com/dylanljones/pyrekordbox |
| **Discogs-EffNet** (MTG, Essentia models) `discogs-effnet-bsdynamic-1.onnx` | 400 Discogs styles, 4/4-vs-broken family, 1280-d sound embedding (kept at 320-d) | **CC BY-NC-SA 4.0**: personal, non-commercial | ONNX | 18 MB, ~2.7 s/track | essentia.upf.edu/models.html; ONNX mirror with SHA-256 in mStream release `discovery-models-1` |
| Essentia's mel filterbank | exact model input; 96×257 weights exported from Essentia once, shipped as a .npy | AGPL-3.0 (Essentia); the weights are the standard Slaney formula | numpy | none | essentia.upf.edu |
| ONNX Runtime | runs the model on CPU, 2 threads, below-normal priority | MIT | pip wheel cp312 win_amd64 | ~13 MB | onnxruntime.ai |
| Browser audio (Edge): `preservesPitch`, Web Audio Biquad/Gain | Lab: key-locked tempo match, 3-band EQ, gain, crossfader | built in | native | none | MDN HTMLMediaElement.preservesPitch |
| FFmpeg | decode | LGPL/GPL build | already installed | — | — |

Licence note: Discogs-EffNet is non-commercial. That fits a personal tool. If COLLIDE were ever sold or bundled
commercially, this model would have to be replaced or licensed from MTG. COLLIDE never ships the model: you fetch it once
with a button, from the published copy, checked against a fixed SHA-256.

## Investigated, not adopted (yet)

| Candidate | Problem it solves | Why not now |
|---|---|---|
| Essentia (Python) | full MIR toolkit (key, rhythm, danceability) | no Windows wheels; AGPL. Used here only in the Linux workspace, to verify the model input |
| essentia.js (WASM) | Essentia inside the browser | AGPL; would move analysis into the UI thread. Possible later for key detection |
| Beat This! (CPJKU, ISMIR 2024), ONNX exports exist | beats/downbeats without Rekordbox | Rekordbox's own grid already covers your library; worth adding for files Rekordbox has not analysed |
| madmom, BeatNet | beats/downbeats | no wheels for Python 3.12 on Windows / PyTorch-heavy |
| librosa | general features, HPSS | pulls numba; the one thing tried from its toolbox (HPSS kick) did not help |
| Panako 2.0 (Six, ISMIR 2014/2021) | find tracks inside recorded mixes despite tempo/pitch changes | Java, AGPL. Best fit for your recorded sets; next candidate for mix analysis |
| Kim et al. 2020 mix-to-track subsequence DTW (mir-aidj/djmix-analysis) | cue points and transition lengths from real mixes | needs the tracklist first (fingerprinting); pairs with Panako |
| Chromaprint / AcoustID | duplicates, identification | not robust to DJ tempo changes; COLLIDE's duplicate check already uses decoded-audio comparison |
| Vande Veire & De Bie 2018 (dnb-autodj) | automatic DnB mixing | DnB-specific rules; its idea of trading innovation against continuity shaped the four intentions |
| rkbx_link, Rekordbox UI automation | live link / automated import | rejected in 0.8/0.9: memory reading or unreliable UI (see REKORDBOX-VS-COLLIDE.md) |
| Rubber Band | high-quality time-stretch | GPL native library; the browser's key lock is enough for auditioning ideas |
| CLAP, musicnn | text or other embeddings | Discogs-EffNet scored best for electronic music in MTG's own comparison and runs in 2.7 s; no need for a second model yet |

## The four intentions (0.10)

Grounding: Vande Veire & De Bie (2018) frame track choice as innovation versus continuity. Kim et al. (ISMIR 2020, 1,557
real mixes) found DJs keep tempo and key changes mostly small. Album-sequencing research (2024) finds energy tends to
alternate rather than climb steadily.

All comparisons are relative to your own library: "more intense" means higher than your usual energy, drum density and
bass. Intentions only order suggestions. Each suggestion shows its reasons in words; the old numeric scores moved to a
tooltip, because a 73 vs 71 implies a precision that musical judgement does not have.

- **Flow**: close in sound, same groove family, similar intensity. Returns nothing rather than a fake match when nothing in your library sounds close (your salsa, for example).
- **Lift**: clearly more intense, still at least somewhat related in sound.
- **Twist**: a different sound or groove family (4/4 ↔ broken), but the blend must still be workable. Tempo pivots (half/double, 3:4) are favoured as the link.
- **Reset**: clearly calmer, still related.

## Known limitations

- Drum density, kick-on-every-beat, syncopation, swing, bassline and energy are COLLIDE's own readings: experimental.
- Sections are COLLIDE's 8-bar novelty estimate. Rekordbox's Phrase analysis would be better, but it is off on your laptop, so no phrase data exists to read yet.
- The style model hears the first 5 minutes of each track only.
- Lab playback lines B up on its mix-in phrase as A reaches its mix-out. It is not sample-accurate beat-matching.
- Taste learning starts at 8 marks, and its weight grows slowly (at most 30% in intention mode).
