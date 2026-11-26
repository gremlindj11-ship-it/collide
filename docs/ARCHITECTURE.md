# Architecture

## What the user sees, and what sits underneath

| User sees | Built from |
| --- | --- |
| **Prepare** | `core.py` (playlists, matching), `quality.py`, `output.py`, `setorder.py`, `gig.py`, `rekordbox.py` |
| **Play** | `setorder.py` (next-track options, advice) |
| **Explore** | `lab/` (the named moves), `ui.py` (the map) |

The interface never shows these names. Underneath, three layers, each depending only on the ones above it:

| Layer | Folder | Stability |
| --- | --- | --- |
| **Core** | `collide/*.py` except `ui.py` | Must stay reliable. Small dependencies (mutagen, numpy, FFmpeg). |
| **Intelligence** | `collide/intel/` | Per-track audio analysis cached in `intel.json`. Stage 1 (tempo, key, fingerprint) needs only numpy and FFmpeg. Heavier models will be optional installs. |
| **Moves** | `collide/lab/` | Allowed to fail. |

## One collection, several sources

`library.py` assembles everything into one list of tracks: Spotify playlists, a rekordbox collection, loose audio and
COLLIDE's own analysis. Per track it uses rekordbox's tempo and key first, then COLLIDE's listen, then Spotify's, and
records which (`Track.bpm_source`, `key_source`) so the interface can say so and the Confidence score can reflect it.
`feed.py` turns measured findings into the discovery feed. `tricks.py` stores Tricks and summarises the playbook.

## Cross-cutting ideas

- **Levels** (`setorder.LEVELS`): FLOW, BLEND, COLLISION, CHAOS decide which transition difficulties are shown and how
  advice is worded. They filter and rephrase; they never lock anything.
- **Four scores** (`setorder.scores`): compatibility, difficulty, novelty, confidence. Kept separate everywhere.
  Internally a single cost still ranks options, because a list needs an order; that cost is never shown as a score.
- **Equipment** (`setorder.Equipment`, saved in `<out>/profile.json`): passed to advice and to any move that asks for it.
- **Feedback** (`setorder.FEEDBACK`, saved in `<out>/ratings.jsonl`): your thumbs up and down, with the scores at the time.

## Rules that keep experiments from breaking the reliable parts

- Core code never imports a move by name. It asks the registry what exists.
- One move is one file in `collide/lab/` that registers itself with `@experiment`.
- A move that fails to import is listed as broken and skipped. A move that crashes returns an error message.
- Every move returns `{"summary", "columns", "rows"}`; rows that describe a pair get the four scores attached
  automatically. A new move appears in the interface with no interface work.
- A move receives `level` and `kit` only if its function asks for them.
- Moves never write to your music files or library.

## Adding a move

```python
# collide/lab/my_idea.py
from . import experiment, track_row

@experiment("my_idea", "My idea", "One line on what it finds.",
            params=[{"name": "anchor", "label": "Track", "type": "track"}], stage="prototype")
def run(tracks, anchor, level="blend", kit=None):
    rows = [track_row(t, _prev=anchor.id) for t in tracks if t.camelot == anchor.camelot and t is not anchor]
    return {"summary": f"{len(rows)} tracks", "columns": ["Artist(s)", "Title", "BPM", "Key"], "rows": rows}
```

## rekordbox safety

`rekordbox.py` reads the user's exported collection and only ever writes a separate file. `verify()` compares the two
and reports any difference that is not a COLLIDE comment note or the COLLIDE playlist folder; the command deletes its
output if that list is not empty. Cue points are not written. When they are, the rule is empty slots only, with a cap per profile.

## Data in the output folder

`.collide-cache.json` (scan and quality results), `report.csv` (file status; the interface reads it),
`profile.json` (your kit), `ratings.jsonl` (your feedback), `tricks.json`, `intel.json` (analysis), `config.json` (music folders),
`imports/` (dropped playlists and the rekordbox collection), `Inbox/` (dropped audio), `Mixes/` (recorded sets), `Library/`, `Playlists/`.

## Interface

A local server on 127.0.0.1 serving one HTML file with no external resources, so it works offline. It can be wrapped as
a desktop app later without changing the Python.


## 0.6: intake and storage

`intake.py` is the only code that puts files in the verified library. `store.py` holds its state in SQLite
(`COLLIDE/collide.db`, write-ahead log, every change in a transaction, integrity check on open, a backup a day in
`COLLIDE/backups`, schema migrations numbered in `store.MIGRATIONS`).

| Table | Holds |
| --- | --- |
| `wanted` | every requested track and which playlists ask for it |
| `files` | every physical file seen: path, size, modified time, SHA-256, state, why, quality, fingerprint, which wanted track it matched, where its library copy is, your approvals |
| `queue` | work to do, attempts, next retry time |
| `history` | what happened to each file and when |
| `owned` | exactly what COLLIDE wrote into rekordbox (folder, playlists, cues) |

Identity, as far as it goes today: a **requested track** (ISRC or Spotify URI), a **physical file** (path + size +
modified time, plus content hash), and a **recording relation** between two files (fingerprint: same / different /
unsure). Proper recording and release-version tables are planned, not built.

Rules the intake keeps: originals are read-only; only COLLIDE's own copies are ever moved (to `Review/Superseded`);
copies are written as `.part` and renamed; a destination name that exists is never reused; one worker at a time
(`collide.lock`); anything interrupted is re-queued on the next run.

### Still in JSON, and the plan

`tricks.json`, `ratings.jsonl`, `intel.json`, `profile.json`, `config.json` are unchanged from 0.5 so existing installs
keep working. They are now written atomically and a damaged one is set aside, not overwritten. Moving them into the
database is one migration each: create the table, import the file if present, keep the file renamed as `.imported`.
Not done in 0.6 because it touches every creative feature and the intake fixes came first.

### Local server

`ui.py` binds to 127.0.0.1 only. Every request must carry a matching Host header; every change must carry a random
per-run token that only the served page knows; requests with a foreign Origin are refused.
