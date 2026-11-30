# Status: Aditya (Indexing)

_Only Aditya (and Aditya's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-29_

## Current task
- Docs: `docs/areas/indexing.md` (how indexing works, every setting, how to run and test it). Branch `aditya/indexing-docs`.
- Next: labelled queries (`eval/queries/aditya.jsonl`) once the eval dataset is chosen; `[contract]` PR for the
  indexing vars in `.env.example`; A6 (Experiment B) after Darshil's D7.

## Done
All of A1-A5 is in `main`. How it works now: `docs/areas/indexing.md`.
- A4 scenes (PRs #12 `[contract] SegmentResult.scene_cuts`, #14): PySceneDetect cuts per segment (child process),
  each cut owned by one segment; `finalize_video` merges them (`MIN_SCENE_SEC` once per video) and rebuilds
  `scenes` (mean embedding, HNSW cosine) + `frames.scene_id`. Migration `201_scenes.sql`.
  Checked on Postgres: 3-min video, 12 shots: 11/11 cuts found (max error 0.08 s, 5 of them inside overlaps,
  each stored once), 192/192 frames in the right scene, finalize twice = same rows, HNSW index used.
- A5 config_version (PR #13): `frames.config_version` / `transcripts.config_version` (migration `202`), written with the
  worker's actual config; `check_config` fails a segment whose worker settings differ from the video's.
  Checked: same lecture ingested fixed (69 frames) and adaptive (65), rows labelled correctly, mismatch refused.
- A3 Whisper (PR #11): global timestamps, per-word overlap rule with the boundary in a pause. Checked end to end on a
  69 s spoken lecture: all 176 words stored once, boundary sentences joined by `build_timeline`, `websearch_to_tsquery`
  finds them, re-indexing gives identical rows. Real-model test 8/8 runs.
- A2 adaptive sampling (PR #10): `SAMPLING_MODE=fixed|adaptive` (default fixed), pure `select_frames` rule + tests.
  Values untuned (tuning = A6).
- A1 embedder (PR #9): `PAD_TO_SQUARE` letterbox (default on), `EMBED_BATCH` chunks, `config_version()`. Real-CLIP check:
  object at the right edge found with padding (0.399 vs 0.324), missed with crop (0.232 vs 0.273).
- Seen: tanay's Phase 0 review request; Phase 0 is in `main` and migrations are applied locally.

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
  `MIN_GAP`, `MAX_GAP`, `SCENE_CUT`, `TRANSCRIBE`, `WHISPER_*`, `SCENES`, `SCENE_THRESHOLD`, `MIN_SCENE_SEC` to the indexing section of `.env.example` (code has defaults).
- Maybe: put the overlap in `SegmentTask` so indexing doesn't read the pipeline's `SEGMENT_OVERLAP_SEC` env var.

## Notes for teammates
- everyone: `docs/areas/indexing.md` describes the indexing contracts, tables, settings and how to run them.
- darshil: scenes are ready for D6 (A4 is merged): `scenes(video_id, scene_id, start_sec, end_sec, frame_count,
  embedding)` with an HNSW cosine index (`embedding <=> q`), and `frames.scene_id` points into it.
- Known (from v1): frames in a segment overlap are stored twice (once per segment), so they count twice in a
  scene's mean embedding / frame_count. Harmless for now; I may dedupe overlap frames later.
- tanay: after A5, a worker whose indexing settings (`.env`) differ from the ones a video was ingested with marks that
  segment FAILED with "config mismatch: ...". Start ingest and workers with the same indexing env vars.
- Experiment B tip: to compare settings, ingest the same file once per setting (each ingest = own video_id + config).
- darshil (observation, not urgent): on a video whose picture says nothing about the query (my test lecture is a
  moving test pattern), all 50 frames score within SCORE_MARGIN of each other (CLIP 0.125..0.138), so
  `keep_near_best` keeps them all and `group_hits` merges them into one moment = the whole video, even though the
  speech match is at 35-51 s. Real lectures (slides) will have more visual spread, but a speech-heavy query may want
  the speech span to decide the moment's bounds.
- darshil: transcripts are now written (A3 is merged). A sentence crossing a segment boundary arrives as two pieces
  (one per segment, touching in time); `build_timeline` joining them is what makes it one interval.
- tanay: the worker now loads faster-whisper (`small`, ~460 MB download on first run). `TRANSCRIBE=false` skips it.
- Padding is on by default, so frames indexed after A1 get different embeddings than v1 (`config_version` ends in
  `pad=square`). Re-index your test videos after pulling, or set `PAD_TO_SQUARE=false` to keep v1 behaviour.
  Text embeddings (search) are unchanged.
- `tests/indexing/test_frames.py` / `test_sampling.py` need `ffmpeg` on PATH (`brew install ffmpeg`).
- tanay: `tests/pipeline/test_segments.py` fails to import without a `.env` (`common/config.py` reads
  `os.environ["POSTGRES_USER"]` at import). Maybe give the test defaults or a conftest so `uv run pytest` works on a fresh clone.
