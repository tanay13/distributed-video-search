# Indexing (Aditya)

Indexing turns one video segment into rows that search can query: CLIP frame embeddings, Whisper transcripts and
scene cuts. Once every segment of a video is done, it merges the cuts into scenes. Code: `vsearch/indexing/`,
`vsearch/models/`. Tests: `tests/indexing/`. Migrations: `db/migrations/2xx`.

## How it connects (contracts)

The pipeline worker (Tanay) calls four functions. Nothing else in indexing is called from outside.

| Function | File | What it does |
|---|---|---|
| `process_segment(task) -> SegmentResult` | `indexing/process.py` | Does the actual work. **Touches no database.** Raises on failure, and the worker marks the segment FAILED. |
| `save_segment(conn, task, result)` | `indexing/persist.py` | Writes the rows. **Does not commit**: the worker commits it in the same transaction that marks the segment DONE. |
| `finalize_video(conn, video_id)` | `indexing/finalize.py` | Runs once, when all segments are DONE, inside the transaction that sets the video READY. Builds scenes. No commit. |
| `config_version()` / `check_config(v)` | `indexing/__init__.py` | Names every setting that changes the output. Ingest stores it on the video. Each worker checks it before doing any work. |

All timestamps are **global video seconds**. Running a segment or `finalize_video` again gives the same database
state: frames are upserted, and transcripts, cuts and scenes are deleted and inserted again.

## What happens to one segment

```
presigned URL ─┬─ sample_frames ── pad_to_square ── CLIP (EMBED_BATCH at a time) ──> frames
               ├─ transcribe_segment (ffmpeg -> 16 kHz wav -> faster-whisper) ──────> transcripts
               └─ segment_cuts (PySceneDetect, child process) ──────────────────────> scene_cuts
```

1. **Frames** (`sampling.py`, `frames.py`). ffmpeg seeks inside the remote file, so only this segment's bytes are
   downloaded.
   - `SAMPLING_MODE=fixed`: one frame every `1/FIXED_FPS` seconds.
   - `SAMPLING_MODE=adaptive` (README §4.2): candidates are decoded at `ANALYSIS_FPS` and compared as 64x36
     grayscale thumbnails (mean absolute difference). `select_frames` keeps a frame on a hard cut (`SCENE_CUT`),
     when the change adds up to `THRESHOLD`, or after `MAX_GAP` seconds with nothing kept. Two kept frames are
     never closer than `MIN_GAP`. It is a pure function, so the same input always gives the same frames.
2. **CLIP** (`models/embedder.py`, `models/image.py`). ViT-B-32 / laion2b_s34b_b79k gives 512-dim vectors,
   L2-normalized. With `PAD_TO_SQUARE` on, frames are letterboxed with CLIP's mean color instead of
   center-cropped. A center crop hides about 44% of a 16:9 frame's width. The embedder picks MPS, CUDA or CPU.
3. **Whisper** (`transcribe.py`). faster-whisper runs with temperature 0, VAD and word timestamps. A video
   without an audio track gives `[]`. Segments overlap, so each **word** belongs to exactly one segment: the one
   whose core contains the word's midpoint. The core boundary sits at the quietest 50 ms of the overlap's middle
   half, on the global time grid, so both neighbours pick the same point. A sentence that crosses the boundary
   is stored as two touching pieces, and `search.timeline.build_timeline` joins them again.
4. **Scene cuts** (`scenes.py`). PySceneDetect `ContentDetector(SCENE_THRESHOLD)`. Each cut belongs to the
   segment whose core contains it (fixed boundary, in the middle of the overlap).
5. **Rows** (`persist.py`). Each row is tagged with the `config_version` the worker actually used.

`SegmentResult.stats` records the counts and per-stage times (`ffmpeg_s`, `clip_s`, `whisper_s`, `scenes_s`),
plus `candidates` and `sampling`. The worker logs them.

## finalize_video: scenes

1. `merge_cuts` reads every segment's `scene_cuts`, sorts them and enforces `MIN_SCENE_SEC` between cuts and
   from the video's start and end. Because the minimum is applied once per video, scenes can't be split at
   segment boundaries.
2. The cuts become intervals over `[0, duration]`. `frames.scene_id` is set to the interval the frame falls in.
3. `scenes` is rebuilt with one row per interval that has frames, with `embedding = l2_normalize(avg(frame
   embeddings))`. Scenes without frames are skipped.

## Tables

| Table / column | Migration | Written by |
|---|---|---|
| `frames(video_id, segment_id, timestamp_sec, embedding)` | `db/init` | `save_segment` (upsert on the key) |
| `frames.scene_id` | `201_scenes.sql` | `finalize_video` |
| `frames.config_version`, `transcripts.config_version` | `202_config_version.sql` | `save_segment` |
| `transcripts(video_id, segment_id, start_sec, end_sec, text)` | `db/init` | `save_segment` (replaces the segment's rows) |
| `scene_cuts(video_id, segment_id, cut_sec)` | `201_scenes.sql` | `save_segment` (replaces the segment's rows) |
| `scenes(video_id, scene_id, start_sec, end_sec, frame_count, embedding, config_version)` + HNSW cosine index | `201_scenes.sql` | `finalize_video` (replaces the video's rows) |

Search queries scenes with `embedding <=> query_vec`, the same operator it uses for frames.

## Settings

All of them are in `vsearch/indexing/settings.py` and read from env vars or `.env`. "In config" means the setting
is part of `config_version()`: changing it changes the output, so ingest and workers must agree on it.

| Env var | Default | In config | Meaning |
|---|---|---|---|
| `SAMPLING_MODE` | `fixed` | yes | `fixed` or `adaptive` |
| `FIXED_FPS` | `1` | yes (fixed) | frames per second in fixed mode |
| `ANALYSIS_FPS` | `4` | yes (adaptive) | candidate frames per second |
| `THRESHOLD` | `0.10` | yes (adaptive) | accumulated mean pixel change that keeps a frame |
| `MIN_GAP` | `0.25` | yes (adaptive) | seconds, minimum distance between kept frames |
| `MAX_GAP` | `20` | yes (adaptive) | seconds, keep at least one frame this often |
| `SCENE_CUT` | `0.25` | yes (adaptive) | single-step change that counts as a hard cut |
| `PAD_TO_SQUARE` | `true` | yes | letterbox instead of center-crop before CLIP |
| `EMBED_BATCH` | `32` | no | frames per CLIP forward pass (memory only) |
| `TRANSCRIBE` | `true` | yes | `false` skips Whisper |
| `WHISPER_MODEL` | `small` | yes | faster-whisper model size |
| `WHISPER_DEVICE` | `auto` | no | `auto` = cuda if available, else cpu |
| `WHISPER_COMPUTE` | `auto` | no | `auto` = float16 on cuda, int8 on cpu |
| `WHISPER_LANGUAGE` | unset | no | e.g. `en`; unset means detect per segment |
| `WHISPER_VAD` | `true` | no | skip silence (fewer hallucinations) |
| `SCENES` | `true` | yes | `false` skips scene detection |
| `SCENE_THRESHOLD` | `27` | yes | ContentDetector threshold; lower = more cuts |
| `MIN_SCENE_SEC` | `1.0` | yes | no scene shorter than this |
| `SCENE_TIMEOUT_SEC` | `300` | no | per-segment limit for the detection child process |
| `KEEP_FRAMES` | `0` | no | `1` copies sampled frames to `./debug_frames/<video>/seg_<n>/` |
| `SEGMENT_OVERLAP_SEC` | `2` | — | owned by the pipeline; indexing reads it to split overlaps |

The CLIP model id is in `vsearch/models/__init__.py`. That way `config_version()` can be computed without importing torch.

## Running it

```bash
uv sync
uv run python scripts/migrate.py                       # applies db/migrations (idempotent)
uv run python -m vsearch.pipeline.ingest lecture.mp4   # stores config_version() on the video
uv run python -m vsearch.pipeline.worker               # indexes PENDING segments, finalizes READY videos
```

- **Ingest and workers need the same indexing env vars.** Otherwise `check_config` fails the segment with
  `config mismatch: ...`.
- Faster dev runs: `TRANSCRIBE=false SCENES=false`. Keep in mind that both settings change `config_version`.
- To compare settings (Experiment B), ingest the same file once per setting. Each ingest gets its own `video_id`
  and config.
- First run downloads models: CLIP (~600 MB) and whisper `small` (~460 MB).

## Tests

```bash
uv run pytest tests/indexing                      # needs ffmpeg on PATH (brew install ffmpeg)
RUN_CLIP_TESTS=1    uv run pytest tests/indexing  # real CLIP: an object at the frame edge is found only with padding
RUN_WHISPER_TESTS=1 uv run pytest tests/indexing  # real whisper on macOS `say` speech across a segment boundary
RUN_DB_TESTS=1      uv run pytest tests/indexing  # finalize_video twice on the docker Postgres (rolled back)
```

## Known limits and gotchas

- **Overlap frames are stored twice**, once for each segment that saw them. They count twice in a scene's
  `frame_count` and mean embedding. That is harmless for now, but it is a candidate for deduplication.
- **OpenCV and PyAV in one process.** Both bundle ffmpeg, and on macOS they clash ("Class ... is implemented in
  both"). That is why scene detection runs in a child process (`python -m vsearch.indexing.scenes URL START END`)
  and the worker never imports `cv2`.
- faster-whisper gets the audio as a numpy array, because its own PyAV decoding crashes with the installed `av`.
- The adaptive sampling values are starting points, not tuned yet. Tuning them is Experiment B (A6), on a
  validation split.
