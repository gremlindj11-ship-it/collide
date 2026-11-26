# Licence

COLLIDE is released under the **GNU General Public License, version 2 or (at your option) any later version**
(`LICENSE`). This is a practical reading by the author of the code, not legal advice.

## Why GPL and not MIT

| Component | How COLLIDE uses it | Its licence | Consequence |
| --- | --- | --- | --- |
| mutagen | imported, to read tags and audio properties | GPL-2.0-or-later | A program that imports it and is distributed must be GPL-compatible. This is what decides the licence. |
| numpy | imported | BSD-3-Clause | No constraint. |
| FFmpeg | run as a separate program the user installs; not bundled, not linked | LGPL or GPL depending on the build | No constraint on COLLIDE's own licence while it is not shipped inside COLLIDE. A packaged app that bundles FFmpeg would have to follow that build's terms. |
| librosa | optional, only for `benchmark` comparisons | ISC | No constraint. |
| pyrekordbox 0.5 | optional, reads a copy of Rekordbox's database and analysis files | MIT | No constraint. Pulls in SQLAlchemy (MIT), construct (MIT), bidict (MPL-2.0, file-level), psutil (BSD-3), python-dateutil (Apache-2.0/BSD), packaging (Apache-2.0/BSD) and sqlcipher3-wheels (zlib; bundles SQLCipher, BSD-style, and OpenSSL, Apache-2.0). All GPL-compatible. |
| onnxruntime | optional, runs the style model on the CPU | MIT | No constraint. |
| Python standard library (sqlite3, http.server) | imported | PSF | No constraint. |

To release under MIT or Apache instead, mutagen would have to be replaced with a permissively licensed tag reader
(for example TinyTag, MIT). That is a contained change in `core.read_audio`, but it has not been done or tested.

## Models and data

COLLIDE ships **no machine-learning model weights and no audio**.

| Item | Status | Licence | What it means |
| --- | --- | --- | --- |
| **Discogs-EffNet** (`discogs-effnet-bsdynamic-1.onnx`, MTG / Universitat Pompeu Fabra) | Optional. Not in this repository. Fetched by the user with a button, SHA-256 checked. | **Non-commercial** (MTG's models page says CC BY-NC-SA 4.0; its licensing page says CC BY-NC-ND 4.0; both are non-commercial). A proprietary licence is available from MTG on request. | Fine for personal, free use. COLLIDE must not bundle it in anything sold, and paid features must not depend on it. Accepting donations or grants for COLLIDE's own code is a grey area for an NC model, so it stays a separate, optional, user-fetched component, and MTG will be asked to confirm. |
| `collide/intel/data/essentia_mel96.npy` | In this repository. | Numbers (a 96-band Slaney mel filterbank) produced by running Essentia's `MelBands`. | The standard Slaney mel formula. The output of a program is not covered by that program's AGPL licence. It is kept as data so the model sees exactly its training input. It could be regenerated from the formula if anyone objects. |
| Essentia (AGPL-3.0) | Not a dependency. Used once, offline, to verify the model's input. | AGPL-3.0 | No effect on COLLIDE. |
| Panako (AGPL-3.0, Java) | Researched for recorded-mix analysis, **not used**. | AGPL-3.0 | If adopted, run it as a separate program, or reimplement its published algorithm (ISMIR 2014, CC BY 4.0 paper) in COLLIDE's own code. |

### Commercially compatible alternatives (if ever needed)

- **LAION CLAP**: music checkpoints published under Apache-2.0 / CC0. It gives general audio-text embeddings, is larger
  (PyTorch, 600 MB+), and has not been benchmarked on DJ material here. It is the first candidate if the style
  model must be replaced.
- **A proprietary licence from MTG** for Discogs-EffNet, possibly as part of a research collaboration.
- **COLLIDE's own features** (rhythm, energy, key) work without any model. They are less accurate for "sounds like".

COLLIDE is built so the model is a plug-in. `collide/intel/styles.py` is the only file that knows about it, and
everything else falls back when it is absent.
## AGPL tools as separate programs: what that does and does not settle

Researched for recorded-set analysis (Olaf and Panako are both AGPL-3.0). This is a practical reading, not legal advice.

- **Separate program or one combined program is a factual and legal question, not a file-layout question.** The FSF's
  position is that pipes, sockets and command-line arguments are *normally* used between separate programs, but if the
  communication is intimate enough (exchanging complex internal data structures) the parts can count as one program.
  COLLIDE would only pass file paths on the command line and read plain-text results: the loosest kind of coupling.
- **Running it does not remove the obligations of distributing it.** If COLLIDE ever *ships* an Olaf or Panako binary
  (in the repository, a release or an installer), that is conveying an AGPL work. It must come with the AGPL text,
  its copyright notices, and the **Corresponding Source** for that exact binary (all source plus build scripts), or a
  valid written offer of it. Keeping it unmodified avoids the extra duty to mark and publish changes.
- **Section 13 (network use)** applies only to a *modified* AGPL program that users interact with remotely. COLLIDE
  runs on 127.0.0.1 for one person, but if anyone ever hosted COLLIDE for others with a modified Olaf, they would
  owe those users the modified source.
- **If it did count as one combined work,** COLLIDE (GPL-2.0-or-later) can be used under GPL-3.0, and GPL-3.0 and
  AGPL-3.0 explicitly allow combination (section 13 of each). The Olaf part would keep its AGPL terms. That is no
  obstacle for a free, open project, and no obstacle for grants or sponsorship, but it would affect anyone wanting to
  make a closed derivative.
- **Plan:** version 1 does **not bundle** Olaf. The user installs it from upstream, and COLLIDE calls it with file paths.
  If bundling becomes worth it, the upstream source archive, licence and build instructions ship next to the binary,
  unmodified. Reimplementing the published landmark algorithm in COLLIDE's own code is the alternative.

## Other components checked

| Component | Licence | Consequence |
| --- | --- | --- |
| beat-link (Deep Symmetry, Pro DJ Link) | Eclipse Public License 1.0 (Maven metadata) | EPL-1.0 is not GPL-compatible for combining. Only as a separate program (for example Open Beat Control over OSC), never imported. Not used yet. |
| crate-digger (USB export parsing) | to be confirmed before use | Not used. |
| All-In-One structure analyser (`allin1`) | to be confirmed before use; PyTorch + NATTEN | Not used. Optional offline analyser at most. |

## Reading Rekordbox's own database

COLLIDE reads a **copy** of the user's own Rekordbox library through pyrekordbox (MIT), which can open the encrypted
`master.db`. COLLIDE ships no key and writes nothing. Reading your own data for interoperability is the purpose, but
laws on technical protection measures differ by country and have not been tested for this use, and AlphaTheta could
object to the method. This is a project risk to keep visible (it is why COLLIDE also works from M3U8 and plain folders),
not a reason to stop.

## Model provenance

COLLIDE-lab fetches Discogs-EffNet from MTG's own site first and only falls back to a mirror. Either way the file must
match a fixed SHA-256.

## Your music

COLLIDE's licence covers COLLIDE. It says nothing about the audio files you give it.
