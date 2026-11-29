# Status: Aditya (Indexing)

_Only Aditya (and Aditya's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-29_

## Current task
- A2 adaptive sampling: PR open (branch `aditya/adaptive-sampling`). Next: A3 Whisper transcripts.

## Done
- A2 (branch `aditya/adaptive-sampling`):
  - `indexing/sampling.py`: `select_frames` (README §4.2 rule as a pure function over (timestamp, diff)),
    `frame_diffs` (64x36 grayscale mean abs diff), `sample_frames` (applies `SAMPLING_MODE`).
  - `SAMPLING_MODE=fixed|adaptive` (default fixed, so nothing changes until we switch). Adaptive decodes candidates
    at `ANALYSIS_FPS=4` and keeps on `SCENE_CUT=0.25`, accumulated change >= `THRESHOLD=0.10` or `MAX_GAP=20`, never
    closer than `MIN_GAP=0.25`. Starting values, untuned (tuning = A6).
  - `config_version()` names all rule settings in adaptive mode; `SegmentResult.stats` adds `candidates` and `sampling`.
  - Tests: `tests/indexing/test_sampling.py` (static, fast motion, drift, cuts, determinism, + real ffmpeg videos).
- A1 merged (PR #9):
  - `models/image.py::pad_to_square`: letterbox with CLIP's mean color instead of center-crop. `PAD_TO_SQUARE` (default true).
  - `embedder.embed_images(paths, *, pad_to_square=None, batch_size=None)`: chunks of `EMBED_BATCH` (default 32),
    images opened per chunk. Positional contract `embed_images(paths)` is unchanged. Empty input -> (0, 512).
  - `indexing.config_version()` now ends in `;pad=square|crop`.
  - Tests: `tests/indexing/test_{image,embedder,config_version}.py`. Real-CLIP check (opt-in, `RUN_CLIP_TESTS=1`):
    red circle at the right edge of a 16:9 frame is found with padding (0.399 vs 0.324) and missed with crop (0.232 vs 0.273).

## In progress
-

## Blocked / waiting on
-

## Requests to others
<!-- One line each, e.g.  "- [ ] → aditya: transcripts for silent videos should return []  (needed for D2)".
     The person it's addressed to ticks it off by mentioning it in THEIR status file, not by editing this one. -->
-

## Contract changes I'm proposing
<!-- Link the [contract] PR, and say what changes for whom. -->
- Small `[contract]` PR later: add `PAD_TO_SQUARE`, `EMBED_BATCH`, `SAMPLING_MODE`, `ANALYSIS_FPS`, `THRESHOLD`,
  `MIN_GAP`, `MAX_GAP`, `SCENE_CUT` to the indexing section of `.env.example` (code has defaults; nothing breaks without it).

## Notes for teammates
- Padding is on by default, so frames indexed after A1 get different embeddings than v1 (`config_version` ends in
  `pad=square`). Re-index your test videos after pulling, or set `PAD_TO_SQUARE=false` to keep v1 behaviour.
  Text embeddings (search) are unchanged.
- `tests/indexing/test_frames.py` / `test_sampling.py` need `ffmpeg` on PATH (`brew install ffmpeg`).
- tanay: `tests/pipeline/test_segments.py` fails to import without a `.env` (`common/config.py` reads
  `os.environ["POSTGRES_USER"]` at import). Maybe give the test defaults or a conftest so `uv run pytest` works on a fresh clone.
