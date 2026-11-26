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
## Your music

COLLIDE's licence covers COLLIDE. It says nothing about the audio files you give it.
