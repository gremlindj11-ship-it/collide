# What Rekordbox already does, and where COLLIDE should not compete

Checked against Rekordbox 7 documentation and your own install (Related Tracks and Track Suggestion are both switched on in your Preferences).

| Rekordbox already has | What it does | COLLIDE's stance |
| --- | --- | --- |
| Related Tracks | Lists tracks matching rules you set: BPM range, key (same / related 1-3), genre, rating, colour, My Tag | Do not rebuild. It is in the booth and works. |
| Track Suggestion: Era, Mood, Association | Metadata similarity: year/BPM, genre/BPM, label/composer | Do not rebuild |
| Collection Radar / Streaming Radar | Similar-sounding tracks from your collection / streaming, from AlphaTheta's trained model; needs "recommendation analysis" | Do not rebuild. It is likely better at plain sound-alike than anything free and local |
| Traffic light key highlighting, Intelligent playlists, My Tag | Filtering and organising | Do not rebuild |
| Auto Relocate, Missing files | Fixing broken paths | Use it (migration plan relies on it) |

## Where COLLIDE can actually do better (in priority order)
1. **Your own history as evidence.** Rekordbox shows histories but never uses them: what you actually played back to back, what you never play, what you play only at the start. COLLIDE already reads the 14 sessions; the "played x2" tag is the first use. Honest limit: 117 transitions, 10 repeats. It shows, it does not rank.
2. **Your Spotify wants against your library.** Rekordbox does not know what you are trying to find. COLLIDE shows "in your playlists, not owned" next to suggestions and in the sources list (377 tracks).
3. **Separate scores instead of one list order.** Rekordbox shows matches; it does not say how hard or how unexpected a move is. Fit / difficulty / novelty / confidence stay separate.
4. **Rules beyond BPM and key for the music you play.** Half-time / double-time (jungle at 165 into house at 125 is not a "bad BPM match"), rhythmic feel (straight vs swung, broken vs four-to-the-floor), bass occupancy. Rekordbox's rules assume one tempo grid. This is where analysis work should go next, measured against your recorded sets.
5. **Library hygiene across apps.** Files outside Rekordbox, duplicates across folders, tracks living in a downloads folder, broken references. Rekordbox only sees its own collection.
6. **Recorded sets.** Rekordbox's `Recording` folder holds recordings of your sets; fingerprinting them can recover real track order and transitions where history is missing. Experimental until tested on one of your recordings.

Not worth building: another sound-alike engine (Collection Radar exists), automatic cue points (Rekordbox does it), anything that writes to Rekordbox's database.
