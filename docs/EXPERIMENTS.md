# COLLIDE: experiment plan

> **0.6 note:** no experiment in this file advanced in 0.6. The release was spent on strict intake and data safety. Nothing here was added as a placeholder.

The lab exists to find out what is possible, cheaply. Each experiment below is a small test with a
measurement and a pass bar, not a feature build. Ones that pass get developed; ones that fail get
written up and parked. Ten attempts for two keepers is a good outcome.

Status key: **built** (in the app now), **ready** (designed, needs audio files to run), **later** (depends on another experiment).

## How every experiment is judged

1. A small fixed test set from your own library (20 to 50 tracks), chosen before running anything.
2. A number: precision, recall, or a blind 1 to 5 listening score from you.
3. A pass bar written down in advance.
4. A time and compute cost per track, measured on your machine.
5. Results appended to `docs/RESULTS.md` with the date, including failures.

Listening scores are also the raw material for "you are the fitness function": every rating is saved,
so later experiments can learn your taste instead of using fixed rules.

## E0. Local analysis base (stage 1 built and benchmarked on generated audio)

**Why:** everything else leaned on Spotify's tempo and key, which are sometimes wrong.

- **Stage 1, done:** tempo, key and a sound fingerprint with numpy and FFmpeg only. Results and failures are in
  `RESULTS.md`. Essentia was ruled out as the base because it has no Windows package on PyPI.
- **Known hard part:** the tempo octave (87 or 174). The research calls this unsolved and often ambiguous to people
  ([Schreiber & Mueller, 2017](https://archives.ismir.net/ismir2017/paper/000137.pdf)), so COLLIDE reports inside a fixed range and always gives the alternative.
- **Stage 1 still to do:** compare with rekordbox on your library (`python -m collide benchmark --xml collection.xml`).
  **Pass:** 90% of tempos within 1% or an octave, 70% of keys the same and 90% the same or a neighbouring key.
  Then the public GiantSteps EDM tempo and key sets ([Knees et al., 2015](https://www.ismir2015.uma.es/articles/246_Paper.pdf)).
- **If key accuracy on real music is poor:** try key profiles built for electronic music
  ([Faraldo et al.](https://mtg.upf.edu/node/3767)) before anything heavier.
- **Stage 2, not started:** beats, downbeats and sections. Candidates: [Beat This](https://arxiv.org/abs/2407.21658)
  (current best published beat tracker) and [All-In-One](https://github.com/mir-aidj/all-in-one) for sections. Both need
  PyTorch, so they will be an optional install. **Measure:** downbeat position by ear on 20 tracks.
- **Unlocks:** stage 1 feeds every score and the feed now. Stage 2 unlocks E3, E4, E5 and suggested cue points.

## E1. Lyric search, rhymes and call-and-response (ready)

**Question:** can we reliably find which tracks say a word, and when?

- **Method:** separate the vocal, use it to find where singing happens, then transcribe those regions with
  Whisper and keep word timestamps. Store a local index of word, track and time. Rhymes and
  question/answer pairs are then text lookups on that index.
- **What the research says:** using source separation to pick segment boundaries (rather than feeding Whisper
  the whole track) gave the best open-source results on a long-form lyrics benchmark, with no training
  ([Syed et al., 2025](https://arxiv.org/abs/2506.15514)). Feeding Whisper separated vocals directly is not
  reliably better ([Jam-ALT](https://arxiv.org/abs/2311.13987)). Singing style hurts accuracy more than the backing track does.
- **Risk:** chopped, pitched and heavily processed vocals, which are common in house, garage and footwork.
- **Measure:** 20 vocal tracks; you pick 5 words or phrases per track that you know are there. Count how many
  are found within 2 seconds, and how many search hits are false.
- **Pass:** 70% of phrases found on clear vocals with under 1 false hit in 5. Report chopped-vocal tracks separately.
- **Note:** about a third of your current library is clearly vocal by Spotify's numbers, so pick the test set from those.
- **Interface:** show the matched words with their timestamps and a play-from-here button; the index stays on your machine.

## E2. Shared samples (ready for stage 1)

**Question:** can we find tracks in your collection that reuse the same recording?

- **Stage 1, unmodified samples:** classic landmark audio fingerprinting, run stem against stem so drums do
  not mask a vocal sample. Cheap and well understood.
- **Stage 2, pitched and stretched:** learned embeddings. Sony's
  [sampleid](https://arxiv.org/abs/2510.11507) (code released under MIT) and a lightweight graph-network
  approach ([Bhattacharjee et al., ISMIR 2025](https://arxiv.org/abs/2506.14684)) are the current open options.
  A 2025 hip-hop study handled samples that were both pitch-shifted and time-stretched, and placed the sample
  within five seconds for half the commercial tracks tested ([Cheston et al.](https://arxiv.org/abs/2502.06364)).
- **Positive controls already in your playlists:** Elia y Elizabeth "Alegria" and its Yuksek remix; "Soy Una Nube" (Bosq remix);
  any original plus remix pair. If stage 1 cannot link those, nothing harder will work.
- **Measure:** recall on 10 known pairs; false links per 100 tracks.
- **Pass:** stage 1 finds 8 of 10 controls with under 5 false links per 100 tracks. Stage 2 is worth pursuing only if it adds links you confirm by ear.
- **Honest framing in the app:** "these sound related", with a confidence, never "this samples that".

## E3. Auditioning vocals over instrumentals (later, needs E0)

**Question:** can the computer shortlist mashups worth hearing?

- **Method:** shortlist pairs by key and tempo, take vocal stem A and instrumental stems B, align on downbeats,
  time-stretch, render 20-second previews, score them, queue the best for you.
- **What the research says:** compatibility can be learned from stems that came from the same song
  ([Huang et al., 2021](https://arxiv.org/abs/2103.14208)); [Stem-JEPA](https://arxiv.org/abs/2408.02514) has public code.
  A 2025 system found that general audio embeddings (CLAP, MERT) do not track mashup compatibility and that
  compatibility is asymmetric: vocal A over B is a different question from vocal B over A
  ([AutoMashup](https://arxiv.org/abs/2508.06516)).
- **Measure:** blind test. 20 top-scored previews mixed with 20 random key-matched ones; you rate each 1 to 5.
- **Pass:** top-scored average at least 1 point above random. If not, the scorer is not adding anything over key and tempo.
- **Scale:** 389 tracks is about 75,000 pairs, so the shortlist step is essential. Run overnight.

## E4. Complementary drops, rhythms and basslines (later, needs E0)

Covers double drops and "negative space" (tracks whose gaps fit each other).

- **Method:** find drops from section labels and energy jumps; per stem, measure when and in which frequency
  bands each track is busy over a 16-bar window; score pairs by low overlap in the bass band and aligned downbeats.
- **Measure:** you rate the top 10 suggested double drops by ear after rendering them.
- **Pass:** 4 of 10 rated "would play".

## E5. Learning from recorded DJ sets (later, needs E0)

Covers transition archaeology and "Ghost DJ" (analysing your own recorded set).

- **Method:** align each known track to the mix recording with subsequence time-warping, which gives where each
  track starts and ends in the mix, the overlap length and tempo changes.
- **Open-source pieces:** [djmix-analysis](https://github.com/mir-aidj/djmix-analysis), from a study of 1,557 real mixes
  ([Kim et al., ISMIR 2020](https://arxiv.org/abs/2008.10267)).
- **Needs:** the mix recording, its tracklist, and the tracks themselves. Start with one of your own recorded sets.
- **Measure:** transition start and end within 2 bars of your hand-marked times, on 10 transitions.
- **Pass:** 7 of 10.

## E6. Musical routes between incompatible tracks (built: Wormhole)

- **Now:** shortest path through the transition graph using tempo, key, energy and genre.
- **Next (after E0):** add "teleport" edges through beatless breakdowns, where tempo can change freely, and use local BPM and key.
- **Measure:** try 5 routes on decks; count transitions you would keep.
- **Pass:** 70% of transitions kept.

## E7. Unexpected connections (built: Odd couples, metadata only)

- **Now:** pairs that mix on tempo and key but share no genre tags or artists, favouring decades apart.
- **Next:** per-stem audio similarity, so two tracks with unrelated tags but a similar drum pattern or bassline get linked.
- **Measure:** of the top 20, how many you would actually play together.
- **Pass:** 6 of 20, which would beat browsing at random by a wide margin.

## E8. Describe-a-sound search (ready)

- **Method:** embed 30-second windows of every track with [LAION-CLAP](https://github.com/LAION-AI/CLAP)'s music checkpoint
  and compare against the embedded text query.
- **Expectation:** timbre and mood words should work; structural requests ("builds for 32 bars") will not, and need E0's section data instead.
- **Measure:** 20 queries you write; is a right answer in the top 5?
- **Pass:** 12 of 20.

## E9. Wordplay in more than one language (ready, extends E1)

Your library has Spanish, Portuguese and French vocals, so English-only testing would mislead.

- **What the research says:** on a four-language lyrics test, Whisper large-v3 got roughly 37% of English words wrong,
  41% of Spanish, 45% of German and 49% of French ([Zhuo et al., 2024](https://arxiv.org/abs/2406.17618)). Expect
  usable search for repeated hooks and clear phrases, not full transcripts.
- **Method:** as E1, with the language detected per track; rhymes by sound (phonemes) per language rather than spelling.
- **Measure:** E1's test, reported per language. Add 10 Spanish or Portuguese tracks to the test set.
- **Pass:** same bar as E1 for hooks and repeated phrases; no claim made about full lyrics.

## E10. Answer, interrupt, complete (later, needs E1 and E0)

**Question:** can we find where one track could answer, cut across or finish another?

- **Method:** from E1's timestamps, find vocal phrases that end on an open bar (a question, an unfinished line, a
  count-in) and phrases in other tracks that start on a downbeat with little before them. Rank pairs by key,
  tempo and meaning (question then answer, "stop" then "go", a matching rhyme).
- **Measure:** you audition 20 proposed pairs rendered as 15-second previews.
- **Pass:** 5 of 20 rated "would use".

## E11. Complementary gaps, not similar sounds (later, needs E0)

- **Method A (measured directly):** per stem and per bar, how busy is each frequency band? Two tracks complement each
  other when one is busy where the other is empty.
- **Method B (learned):** [COCOLA](https://arxiv.org/abs/2404.16969) scores how harmonically and rhythmically coherent
  two stems are together; its trained checkpoints are public.
- **Measure:** blind test of method A, method B and key-and-tempo only, 15 pairs each.
- **Pass:** either method beats key-and-tempo by one point on your 1 to 5 scale.

## E12. Transitions that break the rules on purpose (built: Plot twist, metadata only)

- **Now:** breaks exactly one rule and holds the others. Gear shift (tempos in a 3:2 or 4:3 ratio), trapdoor and liftoff
  (energy cliff at the same tempo and key), time machine (decades apart). Gear shifts are only suggested if your kit has loops.
- **Why one rule at a time:** research on recommendations treats unexpectedness as separate from novelty and finds
  surprise only works when the result is still relevant ([Adamopoulos & Tuzhilin](https://archive.nyu.edu/bitstream/2451/31832/2/Adamopoulos_13.03.pdf);
  [a 2025 interview study](https://arxiv.org/abs/2505.15440) describes several distinct kinds of serendipity).
- **Next (after E0):** tempo ratios checked against real beat positions; twists through beatless breakdowns.
- **Measure:** you try 10 twists on decks and rate them.
- **Pass:** 3 of 10 make it into a set.

## E13. Rendering and auditioning short transitions (later, needs E0)

- **Step 1:** rule-based renders. Align downbeats, time-stretch, crossfade with a bass swap, 30 seconds. Enough to audition.
- **Step 2:** learned mixing moves. [DJtransGAN](https://arxiv.org/abs/2110.06525) learns EQ and fader movements from
  real DJ mixes. Worth trying only if step 1's renders are too crude to judge by.
- **Measure:** do your ratings of rendered previews predict your ratings after trying the same transition on decks? 15 pairs.
- **Pass:** agreement on 11 of 15. If previews do not predict the real thing, they are not worth the compute.

## E14. Learning from your feedback (collecting now)

- **Now:** every thumbs up or down is saved with the pair and its four scores. A liked pair is preferred in future
  suggestions and routes; a disliked pair is avoided. That is memory, not learning.
- **Next:** once there are about 100 ratings, fit your personal weights for tempo, key, energy and novelty, and test
  whether that predicts ratings you have not yet given.
- **Measure:** hold back 20% of ratings; does the fitted model beat the default rules at predicting them?
- **Pass:** better than the defaults on held-back ratings. If not, keep the defaults and say so.

## E15. The universe (built v1: key and tempo layout)

- **Now:** each track is placed by key (angle) and tempo (distance from the centre), so neighbours tend to mix.
  Selecting a track draws its options at your level.
- **Prior work:** a 2022 study built a web interface that maps personal collections from audio embeddings and found it a
  good alternative to browsing by metadata ([Tovstogan et al.](https://repositori.upf.edu/items/a9da39cc-b7fb-4571-9dfd-ac3a38b8973a));
  [Audio Atlas](https://github.com/ETH-DISCO/audio-atlas) is an open-source map built on CLAP embeddings; MIT's Venture DJ
  does the same for DJs. So a sound-based map is proven; ours is different in being laid out by what mixes.
- **Next (after E8):** a second layout by sound, and a toggle between "what mixes" and "what sounds alike".
- **Measure:** do you find tracks you had forgotten? Count rediscoveries in a 20-minute session with each layout.

## Training: becoming a better DJ with your own tracks

Formal research on teaching DJing is thin; the search turned up one study of DJing as a timing skill and commercial
tools that teach by timestamped, transition-by-transition instructions. So these are designs to test, not proven methods.

| Feature | Status | Needs |
| --- | --- | --- |
| **Roulette:** two tracks dealt at your level, get from one to the other | built (early) | nothing |
| **Guided transitions:** step-by-step instructions timed to the two tracks' phrases | planned | E0 |
| **Phrase recognition drills:** "tap when the next phrase starts" on your own tracks | planned | E0 |
| **Beatmatching exercises:** two of your tracks at hidden tempos, match by ear, get your error in BPM | planned | E0 and audio playback at variable speed |
| **Recovery practice:** deliberately drifting or clashing mixes to rescue | planned | E13 |
| **Recorded set feedback:** where your transitions landed against the phrase, how long you overlapped | planned | E5 |

## The playbook: how Tricks, feedback and recorded sets add up

**Now:** Tricks are saved with their technique, difficulty, kit requirements, times, your notes and how often practice
worked. Thumbs are saved with the four scores at the time. The playbook view reports counts, and only states a taste
finding ("you tend to like unexpected pairings") when there are about 12 ratings with a clear gap. Recorded sets can be
imported and are stored untouched.

**Next, in order, each with a check that it is telling the truth:**

1. **Technique tags on Tricks** (bass swap, cut, echo out, loop, double drop) so the playbook can say what you reach for.
2. **Personal weights** from ratings (E14). Check: predicts held-back ratings better than the default rules.
3. **Recorded sets** (E5): find which of your tracks are in the recording and where each transition happened. Check: 7 of
   10 transitions within 2 bars of where you say they were.
4. **Tricks found in your own sets:** a transition you actually played that scored well becomes a suggested Trick.
5. **Habits and blind spots:** keys, tempos and techniques you never use, shown as invitations, not criticism.

The playbook must stay a mirror: it reports what you did and what worked for you, with the evidence, and never invents a style for you.

## Ideas that reuse the same building blocks

| Idea | Built from |
| --- | --- |
| Earworm relay, callback engine | E1 word index or E2 sample links, fed into set ordering as a constraint |
| Musical camouflage | E7 per-stem similarity between one track's outro and another's intro |
| Musical teleportation | E0 section labels (beatless breakdowns) inside E6 |
| Drop surgery | E0 sections plus E3 rendering |
| Mutation (variations of a set) | set ordering with a "risk" dial that rewards rougher, more distant transitions |
| Blind audition | interface only: hide artist and title in the library view |
| Transition evolution | the saved 1 to 5 ratings from E3, E4, E6 and E7 |

## Suggested order

E0 first, because five others depend on it. Then E1 and E2 stage 1 in parallel, since they only need stems.
E8 is independent and quick. E3 to E5 follow once E0 passes.
