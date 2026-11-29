# Status: Aditya (Indexing)

_Only Aditya (and Aditya's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-29_

## Current task
- A4 scenes: branch `aditya/scenes`, built on `aditya/config-version` (A5) + `aditya/contract-scene-cuts`.
  Merge order: `[contract]` PR, then A5, then A4.
- Next: labelled queries (`eval/queries/aditya.jsonl`), `docs/areas/indexing.md`; A6 after Darshil's D7.

## Done
- A4 (branch `aditya/scenes`):
  - `indexing/scenes.py`: PySceneDetect ContentDetector (`SCENE_THRESHOLD=27`) per segment, run in a child process so
    the worker never imports OpenCV (its bundled ffmpeg clashes with PyAV's on macOS). Each cut is owned by the
    segment whose core contains it. `merge_cuts` applies `MIN_SCENE_SEC=1` once per video.
  - Migration `201_scenes.sql`: `frames.scene_id`, `scene_cuts(video_id, segment_id, cut_sec)`,
    `scenes(video_id, scene_id, start_sec, end_sec, frame_count, embedding, config_version)` + HNSW (cosine).
  - `finalize_video`: merge cuts -> intervals over [0, duration], set `frames.scene_id`, rebuild `scenes` with
    `l2_normalize(avg(embedding))`. Scenes without frames are skipped. Idempotent (delete + insert).
  - `config_version()` adds `scenes=content(27,1)|off`. Settings: `SCENES`, `SCENE_THRESHOLD`, `MIN_SCENE_SEC`.
  - Tests: `tests/indexing/test_scenes.py` (+ `RUN_DB_TESTS=1`: finalize twice on Postgres, rolled back).
  - Checked on Postgres with a 3-min video of 12 shots with known cuts (5 inside segment overlaps): 11/11 cuts found,
    max error 0.08 s, each overlap cut stored once, 192/192 frames in the right scene, finalize twice = same rows,
    HNSW index used for scene search.
- A5 (branch `aditya/config-version`):
  - Migration `202_config_version.sql`: nullable `config_version` on `frames` and `transcripts` (+ index), existing rows
    filled from `videos.config_version`. Applied and re-run on local Postgres: idempotent.
  - `save_segment` writes the config the worker actually used (`result.stats["config_version"]`).
  - `indexing.check_config`: `process_segment` raises if the worker's settings differ from the video's (set at ingest),
    so one video never mixes configs. Empty task config (old videos) is accepted.
  - Checked on Postgres: same lecture ingested twice (fixed: 69 frames, adaptive: 65 frames), each row labelled with its
    own video's config; a fixed-mode worker refuses the adaptive video with a clear message.
- A2 + A3 merged (PRs #10, #11).
- A3 (branch `aditya/whisper`):
  - `indexing/transcribe.py`: ffprobe (audio? duration), ffmpeg -> 16 kHz mono wav, faster-whisper (`WHISPER_MODEL=small`,
    cuda/float16 or cpu/int8, temperature 0, VAD, word timestamps). Global timestamps. No audio track -> [].
  - Overlap rule per WORD (midpoint in the segment's core), with the core boundary placed at the quietest 50 ms of the
    overlap's middle half, on the global time grid, so both neighbours pick the same point. A fixed boundary
    (start + overlap/2) lost or doubled words, because each segment's whisper times a word slightly differently.
  - Samples are passed to whisper as a numpy array: faster-whisper's own PyAV decoding crashes with the installed `av`.
  - `persist.save_segment`: delete + insert the segment's transcripts (no commit). `config_version()` adds `whisper=small|off`.
  - Settings: `TRANSCRIBE`, `WHISPER_MODEL/DEVICE/COMPUTE/LANGUAGE/VAD`; reads `SEGMENT_OVERLAP_SEC` (pipeline's env var).
  - Tests: `tests/indexing/test_transcribe.py`. Real model opt-in (`RUN_WHISPER_TESTS=1`, macOS `say`): speech across a
    segment boundary, every word exactly once, 8/8 runs.
  - End to end on Postgres (2026-11-29): a 69 s spoken lecture (macOS `say`, 3 segments) through ingest -> worker.
    All 176 script words stored exactly once with global times; both boundary-crossing sentences split at a pause and
    joined again by `build_timeline`; `websearch_to_tsquery` finds "deadlock", "lock ordering", "page fault",
    "circular wait"; re-indexing a segment gives identical rows.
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
  `MIN_GAP`, `MAX_GAP`, `SCENE_CUT`, `TRANSCRIBE`, `WHISPER_*` to the indexing section of `.env.example` (code has defaults).
- Maybe: put the overlap in `SegmentTask` so indexing doesn't read the pipeline's `SEGMENT_OVERLAP_SEC` env var.
- `[contract] SegmentResult.scene_cuts` (branch `aditya/contract-scene-cuts`): new field `scene_cuts: list[float]`
  (default empty), cuts each segment owns. Nothing changes for tanay/darshil; needed by A4.

## Notes for teammates
- darshil: scenes are ready for D6 once A4 merges: `scenes(video_id, scene_id, start_sec, end_sec, frame_count,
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
- darshil: transcripts are now written (after A3 merges). A sentence crossing a segment boundary arrives as two pieces
  (one per segment, touching in time); `build_timeline` joining them is what makes it one interval.
- tanay: the worker now loads faster-whisper (`small`, ~460 MB download on first run). `TRANSCRIBE=false` skips it.
- Padding is on by default, so frames indexed after A1 get different embeddings than v1 (`config_version` ends in
  `pad=square`). Re-index your test videos after pulling, or set `PAD_TO_SQUARE=false` to keep v1 behaviour.
  Text embeddings (search) are unchanged.
- `tests/indexing/test_frames.py` / `test_sampling.py` need `ffmpeg` on PATH (`brew install ffmpeg`).
- tanay: `tests/pipeline/test_segments.py` fails to import without a `.env` (`common/config.py` reads
  `os.environ["POSTGRES_USER"]` at import). Maybe give the test defaults or a conftest so `uv run pytest` works on a fresh clone.
