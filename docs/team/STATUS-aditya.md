# Status: Aditya (Indexing)

_Only Aditya (and Aditya's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-29_

## Current task
- A1 embedder hardening: PR open (branch `aditya/embedder`). Next: A2 adaptive sampling.

## Done
- A1 (branch `aditya/embedder`):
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
- Small `[contract]` PR later: add `PAD_TO_SQUARE=true` and `EMBED_BATCH=32` to the indexing section of `.env.example`
  (the code has defaults, so nothing breaks without it).

## Notes for teammates
- Padding is on by default, so frames indexed after A1 get different embeddings than v1 (`config_version` ends in
  `pad=square`). Re-index your test videos after pulling, or set `PAD_TO_SQUARE=false` to keep v1 behaviour.
  Text embeddings (search) are unchanged.
- `tests/indexing/test_frames.py` needs `ffmpeg` on PATH (`brew install ffmpeg`).
