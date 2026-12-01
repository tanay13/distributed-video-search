# Status: Tanay (Infrastructure + pipeline)

_Only Tanay (and Tanay's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-30_

## Current task
- T1 crash recovery + retries: PR #26 open (branch `tanay/crash-recovery`).
- T5 FastAPI: PR #27 open (branch `tanay/api`, stacked on T1).
- T6 containers: PR #28 open (branch `tanay/containers`, stacked on T5).
- T2 RabbitMQ: PR open (branch `tanay/rabbitmq`, stacked on T6).
- Focus now: a working demo for the presentation. T3 (Redis claims), T4 (protobuf), T7 (k8s), T8 are on hold.
  Also `eval/queries/tanay.jsonl` and the report section.

## Done
- v1 local prototype (ingest -> worker -> search on Postgres + MinIO).
- Team system: `OWNERS`, `CLAUDE.md`, `docs/WORK_PLAN.md`, STATUS files, `.claude/` ownership hook.
- T0 Phase 0 split (PR #2, merged 2026-11-28).
- T1 crash recovery + retries (branch `tanay/crash-recovery`):
  - Lease: a segment `PROCESSING` longer than `LEASE_SEC` (300) is claimed again; `FAILED` is retried until
    `MAX_ATTEMPTS` (3), then the segment and its video stay `FAILED`.
  - Fencing: `finish_segment` / `mark_failed` lock the segment row and check `worker_id` + `attempt` first, so a slow
    worker whose lease expired can't overwrite the new owner's work.
  - Idle workers wait (`POLL_SEC`) while other segments are in flight; `EXIT_WHEN_IDLE=false` for k8s.
  - `kill -9` check: 4-segment video, worker killed holding segment 1, a second worker finished it; frames (96,
    bit-identical embeddings), scene cuts, scenes and timeline identical to a clean run.
  - `tests/pipeline/conftest.py`: pipeline tests import on a fresh clone without `.env` (aditya's note).
  - `docs/areas/pipeline.md` started.
- T5 FastAPI (branch `tanay/api`): `POST /videos`, `GET /videos/{id}/status`, `POST /search` (calls `search()`,
  adds a presigned `clip_url#t=start,end`), `GET /health`, `GET /health/ready`. Redis search cache (60 s, fails open,
  URLs never cached). Redis added to `docker-compose.yml`. `ingest(path, filename)` keeps the uploaded name.
  Checked: unit tests with fakes; end-to-end test (upload -> worker -> READY -> search -> clip URL -> cache hit);
  live server: search 1.04 s uncached, 0.03 s cached.
- T6 containers (branch `tanay/containers`): `Dockerfile.api`, `Dockerfile.worker` (python:3.13-slim + ffmpeg + uv,
  ~4 GB each because both need torch), compose services `migrate` (one-shot), `api`, `worker` (`--scale worker=N`),
  `model_cache` volume. `S3_PUBLIC_ENDPOINT_URL` so clip URLs are signed for the browser's address. Worker handles
  SIGTERM (finishes its segment, then exits). `scripts/e2e_demo.sh`. Checked: 2 worker containers indexed a demo
  video in parallel, search found the red section at 0-12 s, clip URL opened from the host; `docker stop` mid-segment
  finished the segment and exited in 9 s.
- T2 RabbitMQ (branch `tanay/rabbitmq`): `segment_tasks` (durable, max length + reject-publish, dead-letters to
  `segment_tasks_dlq`), publish after commit with confirms, prefetch 1, ack after commit, Postgres claim per message,
  `QUEUE_BACKEND=postgres|rabbitmq`, `python -m vsearch.pipeline.requeue`. Checked: 2 worker containers drained a
  video; a poison segment reached the DLQ after 3 attempts.

## In progress
-

## Blocked / waiting on
-

## Requests to others
<!-- One line each, e.g.  "- [ ] → aditya: transcripts for silent videos should return []  (needed for D2)".
     The person it's addressed to ticks it off by mentioning it in THEIR status file, not by editing this one. -->
- [ ] → aditya or darshil: review the T1 PR (#26) and the T5 PR (`tanay/api`).
- [ ] → darshil (FYI): `POST /search` calls `search(query, top_k)` and caches the result for 60 s in Redis.

## Contract changes I'm proposing
<!-- Link the [contract] PR, and say what changes for whom. -->
- Small `[contract]` PR later: add `LEASE_SEC`, `MAX_ATTEMPTS`, `POLL_SEC`, `EXIT_WHEN_IDLE`, `REDIS_URL`, `REDIS_PORT`,
  `SEARCH_CACHE_SEC`, `CLIP_URL_EXPIRES_SEC`, `MAX_UPLOAD_MB`, `MAX_TOP_K`, `PRELOAD_MODEL` to the pipeline section of
  `.env.example` (the code has defaults, so nothing breaks without it).

## Notes for teammates
- everyone: after T1, a worker no longer exits while other segments are `PROCESSING`; it waits until they finish or
  their lease runs out. A video whose segment fails 3 times is now `FAILED` (it used to stay `INDEXING`).
- everyone: `scripts/e2e_demo.sh` builds and runs the whole stack in containers. `docker compose up -d` without
  `--build` still works for just the services; add `postgres minio minio-init redis` to start only those.
- everyone: `docker compose up -d` now also starts Redis (port 6379). Run the API with `uv run python -m vsearch.api`.
- everyone: `kill` on `uv run python -m ...` only kills the `uv` wrapper. Use `.venv/bin/python -m ...` when you need
  signals to reach the worker.
- aditya: thanks for the fresh-clone test note; fixed with `tests/pipeline/conftest.py` (no shared-file change).
- aditya, darshil: read your STATUS files and the area docs; nothing is blocked on me for your current tasks.
