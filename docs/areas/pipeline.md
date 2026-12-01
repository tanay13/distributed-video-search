# Pipeline (Tanay)

The pipeline moves work around: it registers uploads, splits videos into segments, hands segments to workers,
and owns the database transactions that save results. Indexing (Aditya) does the per-segment work and search
(Darshil) answers queries; both are called only through the contracts in `vsearch/common/contracts.py`.
Code: `vsearch/pipeline/`. Tests: `tests/pipeline/`. Migrations: `db/migrations/1xx`.

## How a video is indexed

```
ingest(path)                      upload to MinIO, insert videos + segments (PENDING), store config_version()
  │
worker loop ── claim ────────────  one claimable segment -> PROCESSING, attempt + 1      (queue/postgres.py)
  │            process_segment     Aditya: frames -> CLIP, Whisper, scene cuts. No DB.
  │            finish_segment      ONE transaction:
  │                                  check we still own the segment (fencing)
  │                                  save_segment (Aditya, no commit)
  │                                  segment -> DONE
  │                                  last segment? video -> READY + on_video_ready:
  │                                      finalize_video (Aditya) + build_timeline (Darshil)
  │                                COMMIT
  └─ on error ─ mark_failed        segment -> FAILED (retried later), or FAILED for good on the last attempt
```

Segments are `SEGMENT_SEC` (30 s) long and overlap by `SEGMENT_OVERLAP_SEC` (2 s), so an event at a cut is fully
inside at least one segment. Indexing decides which segment owns words and cuts inside an overlap.

## Crash recovery and retries (T1)

The `segments` table is the source of truth for every segment's state:

```
PENDING ──claim──> PROCESSING ──finish──> DONE            (never claimed again)
                      │  │
                      │  └─ error ──> FAILED ──claim (attempt < MAX_ATTEMPTS)──> PROCESSING
                      │                  └─ attempt = MAX_ATTEMPTS: FAILED for good, video FAILED
                      └─ lease expired (worker died) ──claim──> PROCESSING (attempt + 1)
                         or, on the last attempt: FAILED for good, video FAILED
```

- **Lease.** A claim stamps `updated_at`. A segment still `PROCESSING` after `LEASE_SEC` is presumed abandoned
  and can be claimed again. `LEASE_SEC` must be well above one segment's processing time.
- **Retries.** Every claim adds 1 to `attempt`. `FAILED` segments are claimed again until `attempt` reaches
  `MAX_ATTEMPTS`. A just-failed segment goes to the back of the line (claims take the oldest `updated_at` first).
- **Fencing.** A worker whose lease expired may still be alive, only slow. Before writing anything,
  `finish_segment` locks the segment row and checks that `worker_id` and `attempt` are still its own. If not, it
  rolls back and drops its result (`LostLease`). `mark_failed` is fenced the same way.
- **Idle workers wait.** When nothing is claimable but other segments are still `PROCESSING`, a worker polls every
  `POLL_SEC` instead of exiting, because one of those workers may crash. With `EXIT_WHEN_IDLE=false` (k8s pods) it
  waits for new work forever.
- **Why retries are safe.** Indexing's writes are upserts or delete-then-insert per segment, and everything for a
  segment commits in one transaction, so running a segment twice gives the same rows.

Checked with `kill -9` (`LEASE_SEC=20`): a 90 s, 4-segment test video, worker A killed while holding segment 1,
worker B started afterwards. B took segments 2 and 3, waited for the lease, re-claimed segment 1 as attempt 2 and
finished the video. Compared with a clean run of the same file: 96 frames with bit-identical embeddings, the same 2
scene cuts, 3 scenes and timeline row, status READY.

Gotcha: `kill` on `uv run python -m ...` kills the `uv` wrapper, not the worker it started. Run the worker with
`.venv/bin/python -m vsearch.pipeline.worker` (or `exec` it in a container) when signals must reach it.

## RabbitMQ queue (T2)

`QUEUE_BACKEND=rabbitmq` (set in docker compose; local `uv run` defaults to `postgres`, the segments table as queue).

- `ingest` commits the rows, then publishes one persistent message per segment (publisher confirms). The message is
  a pointer: `video_id`, `segment_id`, times, `object_key`, `config_version`. If the queue is full
  (`QUEUE_MAX_LENGTH`, `reject-publish`) the video is deleted again and the API answers `503` + `Retry-After`.
- Workers consume with prefetch 1, claim the segment row in Postgres (attempt + 1, fences an older owner), index,
  commit, and only then ack. Outcomes: done/duplicate → ack; failed with attempts left → requeue; failed on the last
  attempt → reject → `segment_tasks_dlq`.
- A worker that dies loses its connection, and RabbitMQ redelivers its message to another worker right away (no
  lease wait). Indexing runs in a helper thread so the connection keeps answering heartbeats.
- `python -m vsearch.pipeline.requeue [--video ID]` republishes segments that still need work, if Postgres and the
  queue ever disagree. Management UI: http://localhost:15672 (`vsearch` / `vsearch_dev` by default).

Checked in containers: 2 workers split a 4-segment video; a poison segment (missing file) failed 3 times, landed in
`segment_tasks_dlq`, and its video shows FAILED.

## HTTP API (T5)

`vsearch/api/app.py`, a thin FastAPI layer over ingest, the `segments` table and Darshil's `search()`.
Interactive docs at `/docs` while it runs.

| Method | Path | What it does |
|---|---|---|
| `POST` | `/videos` | Multipart upload (field `file`). Streams to a temp file, then `ingest(path, filename)`. `201 {"video_id", "filename", "status": "INDEXING"}`. `400` empty or not a video (ffprobe fails), `413` over `MAX_UPLOAD_MB`. |
| `GET` | `/videos/{id}/status` | `{"status", "filename", "duration_sec", "segments": {total, pending, processing, done, failed}, "progress"}` from Postgres. `404` unknown, `422` not a UUID. |
| `POST` | `/search` | `{"query", "top_k" (1..MAX_TOP_K)}` → `{"query", "cached", "results": [{video_id, filename, start_sec, end_sec, score, clip_url}]}`. `503` if search fails. |
| `GET` | `/health` | Liveness: the process answers. |
| `GET` | `/health/ready` | Readiness: Postgres and MinIO reachable (`503` if not). Reports Redis but doesn't need it. |

- **clip_url** = presigned URL of the original video + `#t=start,end`, so a browser plays just the moment. The URL
  is signed with the MinIO address the API was given (`S3_ENDPOINT_URL`); in containers the browser needs a public
  address (T6).
- **Search cache.** `cache:search:{sha256(top_k | normalised query)}` in Redis for `SEARCH_CACHE_SEC` (60 s). Cached
  results have no `clip_url`; fresh URLs are signed on every response, because presigned URLs expire. Redis down or
  `REDIS_URL=` empty: every request is a miss and search still works. Measured on the live server: 1.04 s uncached,
  0.03 s cached.
- **Blocking work.** Endpoints are plain `def`, so FastAPI runs them in its thread pool and ffprobe, MinIO, Postgres
  and CLIP calls don't block the event loop. CLIP's text encoder is loaded at startup (`PRELOAD_MODEL`).
- Status reads Postgres for now; T3 adds the Redis `job:{video_id}:progress` hash.

```bash
uv run python -m vsearch.api --port 8000            # or: uv run uvicorn vsearch.api.app:app --reload
curl -F file=@lecture.mp4 localhost:8000/videos
curl localhost:8000/videos/<video_id>/status
curl -X POST localhost:8000/search -H 'content-type: application/json' -d '{"query": "red car", "top_k": 5}'
```

## Containers (T6)

`docker compose up --build` runs the whole stack:

| Service | Image | What it does |
|---|---|---|
| `postgres`, `minio`, `minio-init`, `redis` | upstream | storage, bucket creation, cache |
| `migrate` | `vsearch-api` | runs `scripts/migrate.py` once, then exits; `api` and `worker` wait for it |
| `api` | `Dockerfile.api` | FastAPI on `localhost:${API_PORT:-8000}` |
| `worker` | `Dockerfile.worker` | `EXIT_WHEN_IDLE=false`: waits for work forever. `--scale worker=N` runs N |

- **Both images contain torch.** The API embeds query text with the same CLIP model as the frames, so it can't be
  a light image. Both also have ffmpeg (ingest runs ffprobe on uploads).
- **Models** download on first use into the `model_cache` volume (`HF_HOME=/models`), shared by api and workers,
  so they download once and survive rebuilds.
- **Addresses.** Containers reach each other by service name (`postgres:5432`, `minio:9000`, `redis:6379`), set
  under `environment` in compose; everything else comes from `.env`. `S3_PUBLIC_ENDPOINT_URL` makes the API sign
  `clip_url`s for `localhost:9000`, the address a browser can reach (a signature covers the host, so a URL signed for
  `minio:9000` can't just be rewritten).
- **Signals.** Each image starts Python directly in exec form, not via `uv run`, so `docker stop` / `kill` reach the
  process (see the T1 gotcha).

```bash
scripts/e2e_demo.sh                    # build, start, upload a generated video, wait for READY, search
WORKERS=2 scripts/e2e_demo.sh lecture.mp4 "where does he explain big O notation"
docker compose logs -f worker          # follow the workers
docker compose down                    # stop (add -v to also delete the data and model volumes)
```

## Settings

Pipeline settings are in `vsearch/pipeline/settings.py`, API settings in `vsearch/api/settings.py`, all read from
env vars or `.env`.

| Env var | Default | Meaning |
|---|---|---|
| `SEGMENT_SEC` | `30` | segment length, seconds |
| `SEGMENT_OVERLAP_SEC` | `2` | overlap between neighbouring segments |
| `LEASE_SEC` | `300` | a `PROCESSING` segment older than this may be claimed again |
| `MAX_ATTEMPTS` | `3` | tries per segment, counting the first |
| `POLL_SEC` | `5` | how often an idle worker checks again while others hold segments |
| `EXIT_WHEN_IDLE` | `true` | `false`: wait for new work forever (k8s) |
| `REDIS_URL` | `redis://localhost:6379/0` | search cache; empty = no cache |
| `SEARCH_CACHE_SEC` | `60` | how long a cached search result lives |
| `CLIP_URL_EXPIRES_SEC` | `3600` | lifetime of a presigned `clip_url` |
| `S3_PUBLIC_ENDPOINT_URL` | empty | MinIO address a browser can reach, for `clip_url` (compose sets it) |
| `API_PORT` | `8000` | host port of the API container |
| `MAX_UPLOAD_MB` | `2048` | larger uploads get `413` |
| `MAX_TOP_K` | `50` | upper bound for `top_k` |
| `PRELOAD_MODEL` | `true` | load CLIP when the API starts |

## Run it

```bash
docker compose up -d                                    # Postgres + MinIO + Redis
uv run python scripts/migrate.py                        # apply db/migrations (idempotent)
uv run python -m vsearch.pipeline.ingest video.mp4      # register + upload + PENDING segments
uv run python -m vsearch.pipeline.worker                # run in several terminals to share the work
```

## Tests

```bash
uv run pytest tests/pipeline                    # no database needed
RUN_DB_TESTS=1 uv run pytest tests/pipeline     # also the claim / lease / retry SQL on the docker Postgres
uv run pytest tests/api                         # API with fakes, no stack needed
RUN_E2E_TESTS=1 uv run pytest tests/api         # upload -> real worker -> status -> search -> clip URL -> cache
```

The DB and end-to-end tests create a throwaway video and delete its rows afterwards.
