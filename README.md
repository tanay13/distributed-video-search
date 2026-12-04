# A Distributed Video Search Service

**Team:** Tanay Raj, Aditya Gupta, Darshil Anish Shah · Datacenter Scale Computing, CU Boulder, December 2026

**Demo video:** https://youtu.be/fcFqwr2wwvo

Upload videos and search them in plain English. Results are **moments**, not single frames: a video, a start time,
an end time, and a link that plays just that part. Search uses both what is **shown** (CLIP image embeddings) and
what is **said** (Whisper transcripts). It can also check that several events happen **in order**.

> Example queries
> - Picture: `a butterfly`
> - Speech: `where does he talk about students sharing a birthday`
> - Picture + speech: `an old man looking at a brain, this is pretty freaky`
> - Ordered events: `person gets out of a red car and then enters a building`

The whole system runs on one machine with Docker Compose: an API, any number of worker containers, PostgreSQL +
pgvector, MinIO (S3), RabbitMQ and Redis. To run it, see [How to run](#7-how-to-run).

---

## Table of contents

1. [What it does](#1-what-it-does)
2. [Architecture](#2-architecture)
3. [Tech stack and course components](#3-tech-stack-and-course-components)
4. [How it works](#4-how-it-works)
5. [API](#5-api)
6. [Repository layout](#6-repository-layout)
7. [How to run](#7-how-to-run)
8. [Results](#8-results)
9. [Limits and changes from the proposal](#9-limits-and-changes-from-the-proposal)
10. [Team, ownership and docs](#10-team-ownership-and-docs)

---

## 1. What it does

- **Upload and index in the background.** `POST /videos` stores the file in S3 (MinIO), cuts it into 30-second
  segments that overlap by 2 s, and puts one message per segment on RabbitMQ. Workers pick up segments in parallel.
- **Index pictures, speech and scenes.** For each segment a worker samples frames and embeds them with CLIP. It
  transcribes the audio with Whisper and detects scene cuts with PySceneDetect. When a video's last segment
  finishes, the video gets scenes and a timeline.
- **Search in plain English.** A query is matched against frames (coarse to fine: best scenes first, then frames
  inside them) and against 20-second speech windows. The two scores are fused per moment.
- **Ordered events.** An optional LLM planner (Claude) splits a query into events with "A before B within N
  seconds" relations. A temporal reranker then keeps only chains of matches in the right order and close together.
  Without an API key every query is treated as a single event.
- **Survive failures.** A worker acknowledges its message only after the results are committed. If it dies,
  RabbitMQ redelivers the message to another worker. An attempt counter in Postgres stops a slow, half-dead worker
  from overwriting newer results. A segment that fails 3 times goes to a dead-letter queue.
- **Cache searches.** Repeated searches are answered from Redis for 60 s. Playback links are signed fresh on every
  response.

## 2. Architecture

As built:

```text
                       ┌──────────── upload path ─────────────┐
 user ──HTTP──> FastAPI (api)                                  │
   ▲              │  1. file ──────────────────> MinIO (S3)    │   raw/<video_id>/original.mp4
   │              │  2. rows (video, segments) ─> PostgreSQL   │
   │              │  3. one message per segment > RabbitMQ ────┼──> worker × N
   │              │                               segment_tasks│      claim row in Postgres (attempt + 1)
   │              │                               _dlq         │      ffmpeg reads only its segment from S3
   │              │                                            │      frames -> CLIP, audio -> Whisper, scene cuts
   │              │                                            │      ONE transaction: save rows + segment DONE
   │              │                                            │      last segment -> scenes + timeline, video READY
   │              │                                            │      then ack the message
   │              └──────────── search path ───────────────────┘
   │              4. Redis cache? ── hit ──> answer
   │              5. planner (Claude, optional) -> ordered events
   │              6. per event: pgvector frame search + speech full-text search, fused
   │              7. one event: group hits into moments / several: temporal reranker
   └──────────── ranked moments + presigned clip_url (#t=start,end)
```

`architecture.png` is the diagram from our **proposal** (Kubernetes on Google Cloud, gRPC, Redis claims). We
simplified those parts. See [section 9](#9-limits-and-changes-from-the-proposal).

## 3. Tech stack and course components

| Component | What we use | Purpose |
|---|---|---|
| API | FastAPI (REST), interactive docs at `/docs` | Upload, status, search, health |
| Message encoding | JSON | Queue messages and API responses |
| Message queue | RabbitMQ 4.1 | Segment tasks, manual acks, size limit, dead-letter queue |
| Key-value store | Redis 8 | Search result cache (60 s TTL) |
| Object storage | MinIO (S3 API) | Uploaded videos; clip links are presigned S3 URLs |
| Database | PostgreSQL 17 + pgvector | Videos, segments (the job record), frames, scenes, transcripts, timeline, HNSW and GIN indexes |
| Workers | Python 3.13, ffmpeg, PySceneDetect | Segment processing |
| Models | OpenCLIP ViT-B-32 (laion2b_s34b_b79k), faster-whisper `small` | 512-dim frame embeddings, speech to text |
| Query planner | Claude via the Anthropic API, with a one-event fallback | Query to ordered events |
| Containers | Docker, Docker Compose | Run everything; `--scale worker=N` |

Course categories covered (7 of 9): message encoding, API interfaces, message queue, database, key-value store,
containers, storage. We have no separate lock manager: Postgres row locks, leases and attempt numbers protect each
segment. Software-defined networking is not used.

## 4. How it works

### 4.1 Indexing

1. **Upload.** The API streams the file to a temp file, checks it with `ffprobe`, uploads it to MinIO and inserts
   the `videos` row and one `PENDING` row per segment. It stores the indexing `config_version` on the video.
2. **Queue.** It publishes one persistent message per segment, with publisher confirms. The message is a pointer
   (video id, segment id, times, object key, config version), never video bytes. If the queue is full
   (`QUEUE_MAX_LENGTH`, 10,000), the upload is undone and the API answers `503` with `Retry-After`.
3. **Process.** A worker (prefetch 1) claims the segment row: `PROCESSING`, attempt + 1, its worker id. It checks
   that its indexing settings match the video's `config_version`. Then it runs the segment:
   - **frames:** fixed 1 fps by default, or the adaptive rule (`SAMPLING_MODE=adaptive`). Frames are letterboxed,
     not center-cropped, then embedded with CLIP.
   - **speech:** ffmpeg → 16 kHz audio → faster-whisper with word timestamps. In the 2 s overlap each word belongs
     to exactly one segment, so nothing is stored twice.
   - **scene cuts:** PySceneDetect, run in a child process.
4. **Save.** One transaction checks that the worker still owns the segment (fencing), writes frames, transcripts
   and cuts with upserts or delete-then-insert, and marks the segment `DONE`. On the last segment it also builds
   scenes (mean frame embedding per scene), the timeline and the speech windows, and marks the video `READY`. Only
   after the commit is the message acked.

Running a segment twice gives the same database state, so redelivery is always safe.

### 4.2 Searching

```text
query ─> Redis cache? ─> planner ─> events (+ order relations)       no key / any error: whole query = one event
                                      │ for each event
                                      ▼
            CLIP text vector ─> best scenes ─> best frames inside them   (pgvector, cosine)
            content words    ─> matching 20 s speech windows            (Postgres full-text, ts_rank_cd)
                                      │
            fuse: score = w_visual · CLIP similarity + w_speech · text rank   (default 0.8 / 0.2)
                                      │
            one event ─> group nearby hits into moments
            several   ─> temporal reranker ─> fallback to one event if no chain fits
```

- **Temporal reranker** (`vsearch/search/rerank.py`). Dynamic programming over the chain of events. It picks one
  candidate per event in the same video with `t1 < t2 < …`, each gap within the plan's `max_gap_sec`, maximizing
  `sum(score) − λ · sum(gaps)`. The moment is `[t1 − pad, tn + pad]`.
- **Speech matches any content word**, not all of them, because questions contain words the speaker never said
  ("where does he *say* …").
- **Flat pictures.** When every candidate frame scores about the same (a lecture of similar slides), the speech
  matches alone set the moment's bounds.

### 4.3 Failures

| What goes wrong | What happens |
|---|---|
| Worker killed mid-segment | Its connection drops; RabbitMQ redelivers the message at once to another worker (attempt 2) |
| Old worker comes back after its lease expired | Fencing: the save checks worker id + attempt and rolls back (`LostLease`) |
| A segment keeps failing | Requeued until `MAX_ATTEMPTS` (3), then rejected to `segment_tasks_dlq`; video `FAILED` |
| Queue full | Upload refused with `503` instead of overloading workers |
| Redis down | Every search is a cache miss; search still works |
| Planner unavailable | One-event search |
| Postgres and the queue disagree | `python -m vsearch.pipeline.requeue [--video ID]` republishes unfinished segments |

## 5. API

| Method | Path | Description |
|---|---|---|
| `POST` | `/videos` | Multipart upload (field `file`) → `201 {"video_id", "filename", "status": "INDEXING"}`. `400` not a video, `413` too large, `503` queue full. |
| `GET` | `/videos/{video_id}/status` | `{"status", "filename", "duration_sec", "segments": {total, pending, processing, done, failed}, "progress"}` |
| `POST` | `/search` | `{"query": "...", "top_k": 5}` → `{"query", "cached", "results": [...]}` |
| `GET` | `/health` | Liveness |
| `GET` | `/health/ready` | Postgres and MinIO reachable (`503` if not); reports Redis |

Search result item:

```json
{ "video_id": "3ff9de2f-…", "filename": "bunny_3min.mp4", "start_sec": 107.0, "end_sec": 111.0,
  "score": 0.33, "clip_url": "http://localhost:9000/videos/raw/…?X-Amz-…#t=107.0,111.0" }
```

Planner output (also used for hand-written plans in the evaluation):

```json
{
  "events": [
    { "id": 1, "description": "person exits red car", "weights": { "visual": 0.8, "speech": 0.2 } },
    { "id": 2, "description": "person enters building", "weights": { "visual": 0.9, "speech": 0.1 } }
  ],
  "relations": [ { "before": 1, "after": 2, "max_gap_sec": 60 } ]
}
```

## 6. Repository layout

```text
vsearch/
  common/       shared contracts (contracts.py), config, db, storage, logging
  api/          FastAPI app, Redis cache, public clip URLs                         (Tanay)
  pipeline/     ingest, worker loop, queue backends (rabbitmq / postgres), requeue (Tanay)
  indexing/     sampling, frames, Whisper, scene cuts, persist, finalize            (Aditya)
  models/       CLIP embedder                                                       (Aditya)
  search/       planner, retrieve, fusion, grouping, rerank, timeline, CLI          (Darshil)
db/init/        schema for a brand-new database volume
db/migrations/  numbered migrations (1xx Tanay, 2xx Aditya, 3xx Darshil), applied by scripts/migrate.py
eval/           datasets (Charades-STA, MIT lectures), labelled queries, metrics, Experiment C
tests/          per area: api, pipeline, indexing, search
scripts/        e2e_demo.sh, migrate.py, verify.sh
demo/           tears_3min.mp4, the video used in our demo (Tears of Steel, CC BY 3.0)
docs/           area guides (docs/areas/*.md), work plan, team status
Dockerfile.api, Dockerfile.worker, docker-compose.yml
```

## 7. How to run

The video used in our demo is in the repo: `demo/tears_3min.mp4`, the first 3 minutes of *Tears of Steel*
(© Blender Foundation, CC BY 3.0). It has both clear pictures and clear speech, so it shows visual search,
speech search and the two combined. Section 7.4 uses it.

### 7.1 Prerequisites

- **Docker Desktop** (or Docker Engine with Compose v2), running. On a Mac: `open -a Docker`. Give it at least
  8 GB of memory.
- **ffmpeg** on the host, only to generate or cut test videos (`brew install ffmpeg`).
- **[uv](https://docs.astral.sh/uv/)**, only to run tests, the evaluation, or the code outside containers.
- About 25 GB of disk: each image is about 4 to 11 GB, and the models (~1 GB) download on first use into the
  `model_cache` volume.

### 7.2 Configure

```bash
git clone <this repo> && cd distributed-video-search
cp .env.example .env
```

Edit `.env`: set `POSTGRES_PASSWORD` and `MINIO_ROOT_PASSWORD`. Optionally set `ANTHROPIC_API_KEY` to turn on the
query planner (ordered-event search). Without it, every query is one event. Never commit `.env`.

### 7.3 Quick start: one command

```bash
WORKERS=2 scripts/e2e_demo.sh
```

This builds the images, starts every service with two workers, generates a 40-second test video, uploads it, polls
until it is `READY`, and runs a search. It ends with ranked results and a `clip_url`; open the link in a browser.
With your own video and query:

```bash
WORKERS=2 scripts/e2e_demo.sh lecture.mp4 "where does he explain big O notation"
```

The first run is slow, because it builds the images and downloads CLIP and Whisper. Later runs reuse them.

### 7.4 Step by step

**Start the stack** (Postgres, MinIO, Redis, RabbitMQ, migrations, API, two workers):

```bash
docker compose up -d --build --scale worker=2
until curl -fsS localhost:8000/health/ready; do sleep 2; done; echo
docker compose ps
```

**Use the demo video.** `demo/tears_3min.mp4` is already in the repo, so you can skip straight to the upload.
Any other MP4 works too. These commands cut 3 minutes of openly licensed videos from the Internet Archive
(the last one recreates `demo/tears_3min.mp4`):

```bash
mkdir -p ~/vsearch-demo && cd ~/vsearch-demo
ffmpeg -y -ss 0   -t 180 -i "https://archive.org/download/BigBuckBunny_124/Content/big_buck_bunny_720p_surround.mp4" -c copy bunny_3min.mp4
ffmpeg -y -ss 600 -t 180 -i "https://archive.org/download/MIT6.006S20/MIT6_006S20_02_04_Lecture_1_300k.mp4" -c copy lecture_3min.mp4
ffmpeg -y -ss 0   -t 180 -i "https://archive.org/download/Tears-of-Steel/tears_of_steel_720p.mp4" -c copy tears_3min.mp4
cd -
```

Big Buck Bunny and Tears of Steel © Blender Foundation, CC BY 3.0. MIT 6.006 Lecture 1, MIT OpenCourseWare,
CC BY-NC-SA 4.0.

**Upload, watch, search** (or do the same from http://localhost:8000/docs). From the repo root:

```bash
curl -F file=@demo/tears_3min.mp4 localhost:8000/videos     # -> {"video_id": "...", "status": "INDEXING"}
curl localhost:8000/videos/<video_id>/status                 # repeat until "status": "READY" (about 50 s, 2 workers)
curl -X POST localhost:8000/search -H 'content-type: application/json' \
     -d '{"query": "an old man looking at a brain, this is pretty freaky", "top_k": 3}'
```

These are the queries from our demo. Run the first two, then the third, to see picture and speech working together:

| Query | What it searches | Top result in `tears_3min.mp4` |
|---|---|---|
| `an old man looking at a brain` | picture only | not specific enough on its own |
| `this is pretty freaky` | speech only | about 50–63 s: the right area, but it spans two scenes |
| `an old man looking at a brain, this is pretty freaky` | picture + speech | about 57–64 s: a man with a mechanical eye looks at a brain on a plate |
| `a man and a woman on a bridge in amsterdam, she says we're done` | picture + speech | about 24–54 s (the break-up; "We're done" at 44 s) |
| `a rocket engine countdown, four three two one` | picture + speech | about 4–10 s |

Times and scores shift a little depending on which other videos are indexed.

Paste a result's `clip_url` into a browser and it plays from `start_sec`. Run the same search again within 60 s
and the response says `"cached": true`.

**Look inside:**

| What | Where | Login |
|---|---|---|
| API docs | http://localhost:8000/docs | none |
| RabbitMQ (`segment_tasks`, `segment_tasks_dlq`) | http://localhost:15672 | `vsearch` / `vsearch_dev` |
| MinIO (bucket `videos`) | http://localhost:9001 | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` from `.env` |
| Worker logs | `docker compose logs -f worker` | |
| Database | `docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'` | |
| Cache keys | `docker compose exec redis redis-cli --scan --pattern 'cache:search:*'` | |

**Kill a worker mid-job.** Upload a longer video, then while the workers log `claimed` lines:

```bash
docker kill $(docker compose ps -q worker | head -1)
```

The other worker claims the dropped segment again (`attempt 2`) and the video still reaches `READY` with
`"failed": 0`. Bring the second worker back with `docker compose up -d --scale worker=2`.

**Stop or reset:**

```bash
docker compose down        # stop; data and models stay in their volumes
docker compose down -v     # also delete every volume: indexed videos, database, and the model cache
```

### 7.5 Run without containers (development)

The infrastructure still runs in Docker, but the Python code runs on the host. This is faster to iterate on and
can use the Mac GPU (MPS) for CLIP.

```bash
uv sync
docker compose up -d postgres minio minio-init redis rabbitmq
uv run python scripts/migrate.py                         # idempotent
uv run python -m vsearch.pipeline.ingest video.mp4       # upload + PENDING segments
uv run python -m vsearch.pipeline.worker                 # run in several terminals to share the work
uv run python -m vsearch.search "a person opens a door" --top-k 5
uv run python -m vsearch.api --port 8000                 # the API on the host
```

On the host the queue defaults to the Postgres `segments` table (`QUEUE_BACKEND=postgres`). Set
`QUEUE_BACKEND=rabbitmq` to use RabbitMQ. Ingest and workers must use the same indexing settings, or segments fail
with `config mismatch`. For faster dev runs set `TRANSCRIBE=false SCENES=false`.

### 7.6 Tests

```bash
uv run pytest                                   # 213 tests with fakes: no database, models or API key
RUN_DB_TESTS=1      uv run pytest tests/pipeline tests/indexing   # claims, leases, fencing on the docker Postgres
RUN_CLIP_TESTS=1    uv run pytest tests/indexing                  # real CLIP
RUN_WHISPER_TESTS=1 uv run pytest tests/indexing                  # real Whisper (macOS `say` audio)
RUN_E2E_TESTS=1     uv run pytest tests/api                       # upload -> worker -> status -> search -> cache
```

### 7.7 Evaluation (Experiment C)

```bash
uv run python -m eval.charades_sta       # 150 Charades-STA clips (non-commercial licence: never commit them)
uv run python -m eval.charades_levels    # compositional + ordered queries from Charades' labels
uv run python -m eval.lectures           # 3 MIT OpenCourseWare lectures
# index them (ingest + worker), then:
uv run python -m eval.experiment_c --queries eval/queries/darshil.jsonl \
    eval/data/charades_sta/queries.jsonl eval/data/charades_sta/queries_levels.jsonl --split test
```

Results go to `eval/data/results/exp_c/` (git-ignored). See `docs/areas/search.md`.

### 7.8 Troubleshooting

| Symptom | Fix |
|---|---|
| Connection reset right after `docker compose up` | The API is still starting: wait for `/health/ready` |
| `/health/ready` returns `503` | Postgres or MinIO not healthy yet: `docker compose ps`, then `docker compose up -d` |
| Status stays `pending` | No workers: `docker compose up -d --scale worker=2` (a `docker kill`ed worker does not restart itself) |
| Segments `FAILED` with "config mismatch" | Indexing settings in `.env` changed between upload and worker start: restart workers, upload again |
| `clip_url` says "Request has expired" | Links last 1 hour: search again |
| Everything slow the first time | Models are downloading into `model_cache` |
| Windows: each request takes ~2 s | Set `POSTGRES_HOST=127.0.0.1` and `S3_ENDPOINT_URL=http://127.0.0.1:9000` |

All settings, with defaults, are listed in `docs/areas/pipeline.md`, `docs/areas/indexing.md` and
`docs/areas/search.md`.

## 8. Results

Measured on 3 December 2026 on one MacBook Air (services in Docker, workers on macOS). These are not cloud speeds.
Details are in the final report.

| | Result |
|---|---|
| Indexed | 153 videos, 3.84 h, 581 segments, 14,690 frames, no retries needed |
| Indexing speed, one worker | Lectures with Whisper: 4.3× faster than real time (Whisper is 85% of the time). Activity clips without speech: 31× |
| Scaling (10-min lecture, 22 segments) | 136 s with 1 worker, 109 s with 2, 115 s with 4. Four workers share one CPU, so they gain nothing |
| Crash recovery (`kill -9`, 3 runs) | 3/3 videos finished; segment taken over in 4–5 s, saved in 11–12 s; stored data identical to a run with no crash |
| Search latency (100 queries) | Median 52 ms uncached, 12.5 ms from the Redis cache |
| Tests | 228 pass (213 by default, 15 need a real service or model) |

**Search accuracy** (Recall@1 at IoU 0.5; ordered search uses hand-written plans):

| Query set | Frame-only | Picture + speech | Ordered |
|---|---|---|---|
| Lectures, events in order, right video | 0/4 | 0/4 | **3/4** |
| Lectures, events in order, all 153 videos | 0/4 | 0/4 | **2/4** |
| Charades, events in order, right video | **6/29** | 6/29 | 2/29 |
| Charades, simple, right video | 88/446 | 88/446 | 88/446 |

Ordered search helps when events are minutes apart and each one has its own spoken cue (lectures). It does worse
on short 30-second household clips. Finding the right clip among 150 similar ones is close to chance.

## 9. Limits and changes from the proposal

**Limits**

- Search accuracy is weak on many similar short clips; the lecture sample is small (12 queries).
- The Claude planner has been tested only with a fake client. Without a key, queries are one event.
- Scaling was measured on one laptop. Whisper on the CPU is the main bottleneck.
- One Postgres and one MinIO, with no replication. Frame search has no approximate index (scenes do, via HNSW).
- CLIP can't read on-screen text (no OCR).
- Not ready for public use: no login, no per-user data, no rate limit.
- A rejected upload can leave an orphan file. If the API dies between commit and publish, run
  `python -m vsearch.pipeline.requeue`.

**What changed from the proposal**

| Proposed | Built |
|---|---|
| Kubernetes on Google Cloud, GPU node | Docker Compose on one machine; `--scale worker=N` |
| gRPC + Protocol Buffers | REST + JSON |
| Redis keys with expiry for segment claims | Postgres row locks, leases and attempt-number fencing |
| Redis job progress hash | Status read from the `segments` table |
| Spark timeline job, Milvus / etcd | PostgreSQL (timeline, speech windows, pgvector) |
| Experiments A–D | A (scaling), C (temporal search) and D (crash recovery) run. B (adaptive vs fixed sampling) not run: adaptive sampling is built but off by default |
| OCR, captions, autoscaling, dashboards | Not built |

## 10. Team, ownership and docs

| Area | Owner | Code | Guide |
|---|---|---|---|
| Infrastructure + pipeline (API, queue, workers, containers) | Tanay | `vsearch/api`, `vsearch/pipeline` | `docs/areas/pipeline.md` |
| Indexing (sampling, CLIP, Whisper, scenes) | Aditya | `vsearch/indexing`, `vsearch/models` | `docs/areas/indexing.md` |
| Search (planner, retrieval, fusion, reranker, evaluation) | Darshil | `vsearch/search`, `eval` | `docs/areas/search.md` |

- Cross-area function signatures and data shapes: `vsearch/common/contracts.py`. Ownership rules: `OWNERS`,
  `CLAUDE.md`. Plan: `docs/WORK_PLAN.md`.
- Work on `<name>/<topic>` branches and open a pull request into `main`; a teammate reviews before merging.
- Every log line carries `video_id`, `segment_id` and `worker_id`. All timestamps are global video seconds.
- Data credits: Charades / Charades-STA (non-commercial research use; not included), MIT OpenCourseWare 6.006 and
  6.172 lectures (CC BY-NC-SA 4.0), Blender Foundation open movies (CC BY 3.0).
