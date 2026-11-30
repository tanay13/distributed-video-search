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

## Settings

All in `vsearch/pipeline/settings.py`, read from env vars or `.env`.

| Env var | Default | Meaning |
|---|---|---|
| `SEGMENT_SEC` | `30` | segment length, seconds |
| `SEGMENT_OVERLAP_SEC` | `2` | overlap between neighbouring segments |
| `LEASE_SEC` | `300` | a `PROCESSING` segment older than this may be claimed again |
| `MAX_ATTEMPTS` | `3` | tries per segment, counting the first |
| `POLL_SEC` | `5` | how often an idle worker checks again while others hold segments |
| `EXIT_WHEN_IDLE` | `true` | `false`: wait for new work forever (k8s) |

## Run it

```bash
docker compose up -d                                    # Postgres + MinIO
uv run python scripts/migrate.py                        # apply db/migrations (idempotent)
uv run python -m vsearch.pipeline.ingest video.mp4      # register + upload + PENDING segments
uv run python -m vsearch.pipeline.worker                # run in several terminals to share the work
```

## Tests

```bash
uv run pytest tests/pipeline                    # no database needed
RUN_DB_TESTS=1 uv run pytest tests/pipeline     # also the claim / lease / retry SQL on the docker Postgres
```

The DB tests create a throwaway video and delete it afterwards.
