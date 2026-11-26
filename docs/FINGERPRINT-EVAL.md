# Evaluating track identification in recorded sets

"Percentage of tracks identified" hides the failures that matter. Every run of recorded-set analysis is scored on all of the following, per recording, never as one number.

## Ground truth
For each test recording you annotate, once, in a small annotation view: the tracks in order, and for each one where it becomes audible (entry) and where it is gone (exit). This takes about 10 minutes per hour of mix. Without it there is no evaluation, only impressions.

## Metrics
| Metric | Definition | Why |
|---|---|---|
| **Coverage (recall)** | ground-truth tracks found / ground-truth tracks | misses |
| **False positives** | identifications not in the ground truth: count, per hour, and precision = correct / all identifications | a wrong track is worse than a missed one: it teaches the wrong transition |
| **Order accuracy** | Kendall's tau between true and found order of the matched tracks, plus normalised edit distance of the whole sequence | a set is a sequence; right tracks in the wrong order give wrong transitions |
| **Timing accuracy** | absolute error of entry and exit times: median, 90th percentile, and % within one bar and within 8 s | transitions are defined by these times |
| **Transition recovery** | true A→B transitions recovered with both tracks right and the overlap window within 8 s | what COLLIDE actually learns from |
| **Confidence curve** | precision and coverage as the match threshold varies | choose a threshold on purpose, not by default |
| **Conditions** | each metric split by tempo change (±0–3%, 3–8%, >8%), overlap length and whether EQ/filters were used | where it breaks |
| **Cost** | run time and peak memory per hour of audio on the laptop | it must not disturb a performance |

## Rules
- Report every metric with the number of tracks and transitions it rests on.
- A pilot "passes" only if precision is at least 95% (false positives are costly), coverage is at least 80%, order is fully right for the matched tracks, and median entry error is under 8 s.
- Identified transitions are stored as **observed** evidence. They never count as approval until you confirm them.
