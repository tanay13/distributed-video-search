# Search (Darshil)

Search turns a plain-English query into a ranked list of moments: a video, a start time and an end time. It also
builds the per-video timeline, and it holds the evaluation tools. Code: `vsearch/search/`, `eval/`. Tests:
`tests/search/`. Migrations: `db/migrations/3xx`. Experiment C: `eval/experiment_c.py`.

## How it connects (contracts)

| Function | File | Who calls it | What it does |
|---|---|---|---|
| `search(query, top_k=5) -> list[Moment]` | `search/service.py` | the CLI, the API (Tanay, T5) | Answers a query. **Read-only.** |
| `build_timeline(conn, video_id)` | `search/timeline.py` | `pipeline.hooks.on_video_ready` | Rebuilds the video's timeline and speech windows. **No commit**, idempotent (delete, then insert). |

`search_with_plan(query, plan, top_k, only_video=None)` is the same engine with a plan you pass in. Experiments use
it to force a plan (for example frame-only) or to ask "where in *this* video?". The `search()` signature is frozen.

Search reads `videos`, `frames`, `scenes` and `transcripts` (written by indexing) and writes only its own tables:
`timeline` (migration `301`) and `speech_windows` (migration `302`). All times are **global video seconds**.

## How a query is answered

```
query ──> planner ──> events + "A before B within N s" relations   (falls back to: the whole query = one event)
              │
              ▼  for each event
        retrieve ── CLIP frames (best scenes first, then frames inside them)
              │  └─ speech windows that match the event's words
              ▼
        fuse ── score = w_visual * CLIP similarity + w_speech * text rank   (the event's own weights)
              │
              ├─ one event ───> group nearby hits into moments (start -> end)
              └─ several ─────> temporal reranker keeps chains in the right order, close together
              ▼
        moments, best first          (if nothing satisfies the order: fall back to a one-event search)
```

### The pieces

| Step | File | What it does |
|---|---|---|
| **Plan** | `planner.py` | One call to Claude with a JSON schema turns the query into a `QueryPlan` (README §5.3). The answer is checked strictly by `validate_plan` (1 to 4 events, ids, weights 0 to 1, positive gaps, relations forming one chain). **Any** failure (no key, network, timeout, refusal, bad JSON) returns the one-event fallback, so search never fails because of the planner. Good plans are cached by query hash. |
| **Retrieve** | `retrieve.py` | `visual_candidates`: the best `CANDIDATE_SCENES` scenes by their mean embedding, then the best `CANDIDATE_FRAMES` frames inside them (falls back to every frame when a video has no scenes). `transcripts`: speech windows matching **any** content word (see below). Both accept a file name to search one video only. |
| **Fuse** | `fusion.py` | Combines picture and speech (README §5.7). A frame inside a matching speech span gets the speech bonus. A speech match with no frame under it still becomes a result that spans the whole window, so spoken moments are found even when CLIP finds nothing. |
| **Group** | `grouping.py` | Hits close in time (same video) become one moment. The same timestamp indexed twice (segment overlap) keeps its best score. |
| **Rerank** | `rerank.py` | Dynamic programming over the chain of events. It picks one candidate per event with `t1 < t2 < ...`, each pair within the plan's `max_gap_sec`, maximizing `sum(score) - RERANK_LAMBDA * sum(gaps)`. The moment is `[t1 - pad, tn + frame + pad]`. |
| **Timeline** | `timeline.py` | Merges frames into visual intervals and joins speech pieces cut by a segment boundary into one interval. Builds the speech windows. |

Three rules worth knowing:

- **Any word, not every word.** A question such as "where does he say deadlock" contains words the speaker never
  said ("say"). Requiring all words (`websearch_to_tsquery`) found nothing on real data, so the query is turned into
  an OR of its content words and `ts_rank_cd` ranks windows that contain more of them higher.
- **Speech windows.** A Whisper piece is one sentence (about 2 s). A useful answer is a few sentences. So
  `build_timeline` also writes overlapping windows of about 20 s (a new one every 10 s), and speech search ranks
  windows. This turned lecture answers from single sentences into human-sized spans. `SPEECH_WINDOWS=false` goes
  back to single pieces.
- **Flat pictures.** If the best and worst candidate frame scores differ by less than `FLAT_VISUAL_SPREAD`
  (a lecture of near-identical slides), the picture says nothing about the query, and the speech matches alone
  decide the moment's bounds.

## Settings

All of them are in `vsearch/search/settings.py` and read from env vars or `.env`.

| Setting | Default | Meaning |
|---|---|---|
| `CANDIDATE_FRAMES` | `50` | nearest frames fetched per event |
| `SCORE_MARGIN` | `0.05` | keep frames within this much of the best CLIP score |
| `MERGE_GAP_SEC` | `2.0` | hits this close (same video) become one moment |
| `COARSE_TO_FINE` | `true` | `false` searches every frame |
| `CANDIDATE_SCENES` | `10` | scenes kept in the coarse step |
| `CANDIDATE_TRANSCRIPTS` | `50` | speech rows fetched per event |
| `W_VISUAL` / `W_SPEECH` | `0.8` / `0.2` | weights for a plain (one-event) query |
| `FLAT_VISUAL_SPREAD` | `= SCORE_MARGIN` | below this spread the picture is ignored |
| `SPEECH_WINDOWS` | `true` | rank 20 s windows instead of single pieces |
| `SPEECH_WINDOW_SEC` / `SPEECH_WINDOW_STRIDE_SEC` | `20` / `10` | window length / step |
| `RERANK_LAMBDA` | `0.01` | penalty per second of gap between events |
| `RERANK_PAD_SEC` | `1.0` | context added around an ordered answer |
| `RERANK_CANDIDATES_PER_EVENT` | `100` | best hits kept per event for the reranker |
| `TIMELINE_JOIN_SEC` | `0.5` | speech pieces this close across a segment boundary are one |
| `TIMELINE_VISUAL_GAP_SEC` | `10.0` | frames this close form one visual interval |
| `PLANNER_MODEL` | `claude-opus-5-5` | any Claude model id; a cheaper one works too |
| `PLANNER_EFFORT` / `PLANNER_TIMEOUT_SEC` | `low` / `15` | planning is a small task |
| `PLANNER_MAX_EVENTS` / `PLANNER_CACHE_SIZE` | `4` / `256` | limits |

The planner key is `ANTHROPIC_API_KEY` in `.env`. Without it search still works: every query is one event.

## Tables

| Table | Migration | Written by |
|---|---|---|
| `timeline(video_id, start_sec, end_sec, kind, text)`: `visual` or `speech` intervals | `301_timeline.sql` | `build_timeline` |
| `speech_windows(video_id, start_sec, end_sec, text, search_vector)` + GIN index | `302_speech_windows.sql` | `build_timeline` |

Both are rebuilt per video, so they can always be regenerated from frames and transcripts. For videos indexed
before a migration, call `build_timeline` for them again.

## Run it

```bash
uv run python -m vsearch.search "a person opens a door" --top-k 5
```

On Windows with Docker Desktop, `localhost` costs about 2 s per connection (IPv6 is tried first). Set
`POSTGRES_HOST=127.0.0.1` and `S3_ENDPOINT_URL=http://127.0.0.1:9000` to avoid it.

## Evaluation

| Piece | File | What it does |
|---|---|---|
| Activity clips | `eval/charades_sta.py` | Downloads 150 Charades-STA clips (about 1.2 h, 251 MB) by HTTP range requests from the 16 GB archive, with a fixed seed so everyone gets the same set. 446 simple queries with true times. |
| Lectures | `eval/lectures.py` | Downloads three MIT OpenCourseWare lectures (2.6 h, 366 MB, CC BY-NC-SA) and checks size and SHA-1. Writes the attribution text. |
| Extra query levels | `eval/charades_levels.py` | Builds 40 compositional ("A while B") and up to 40 temporal ("A and then B") queries from Charades' own timed action labels. The true span is at most 40% of the clip, because with longer spans "return the whole video" scores well. |
| Our own queries | `eval/queries/darshil.jsonl` | 12 lecture queries, 4 per level, each with a hand-written plan. Times were checked by watching the video. |
| Metrics, harness | `eval/metrics.py`, `eval/run_eval.py` | Recall@K at IoU 0.3 and 0.5, mean IoU, right-video hit, per level. Videos are split into val and test by file name. |
| Experiment C | `eval/experiment_c.py` | All arms side by side with 95% intervals and paired win/loss counts. |

**The Charades data is licensed for non-commercial research and may not be redistributed.** Never commit it.
`eval/data/` has its own `.gitignore`. Each teammate runs the scripts to get the same data.

Get the data and run the experiment:

```bash
uv run python -m eval.charades_sta            # downloads the clips
uv run python -m eval.charades_levels         # builds the two extra levels
uv run python -m eval.lectures                # downloads the lectures
# index them (ingest + worker), then:
uv run python -m eval.experiment_c --queries eval/queries/darshil.jsonl \
    eval/data/charades_sta/queries.jsonl eval/data/charades_sta/queries_levels.jsonl --split test
```

The plots need `matplotlib`, which is deliberately **not** a project dependency. Without it the runner prints the
tables and skips the plots. To get the plots too, add it for that one run:
`uv run --with matplotlib python -m eval.experiment_c ...` (this changes neither `pyproject.toml` nor `uv.lock`).

A query line: `{"id", "level", "query", "video": "<file name>", "start_sec", "end_sec", "plan"?}`. `video` is the
**file name**, because the database's `video_id` is a new UUID for every ingest. `plan` is a hand-written query
plan (same JSON as the planner returns). With it, Experiment C needs no API key.

**Arms:** `frame-only` (picture only, one event), `single-event` (picture and speech, one event),
`ordered` (the plan), and `whole-video` (a **reference**, told the right video, answers the whole clip: a real arm
must beat it).

### What Experiment C found

Pooled over validation and test (nothing was tuned on either). Recall@1 at IoU 0.5.

| Queries | frame-only | single-event | ordered | whole-video |
|---|---|---|---|---|
| lecture temporal, all videos (n=4) | 0/4 | 0/4 | **3/4** | 0/4 |
| Charades temporal, inside the right video (n=29) | **8/29** | 8/29 | 2/29 | 0/29 |
| lecture compositional, inside the right video (n=4) | 0/4 | 2/4 | 2/4 | 0/4 |

Reading it honestly: ordered-event search helps when the events are far apart and have distinct spoken cues
(lectures). It does not help on short activities in 30-second clips, where it does worse. Searching all 150
Charades videos is near zero for every arm (the right video is in the top 5 only about 5 to 12% of the time),
because Charades-STA is a benchmark for locating a moment in a *known* video. The lecture sample is tiny (4 per
level), and those queries were written from the transcript's own words, which favours text search.

## Tests

```bash
uv run pytest tests/search
```

They use fakes (a fake connection, a fake embedder, a fake Claude client). They need no database, no CLIP and no
API key. The SQL was checked separately against real Postgres. The one test that draws a plot skips itself if
`matplotlib` is not installed.

## Known limits

- The planner has never been run against the real API (no key so far). Its parsing and fallback are tested with a
  fake client.
- The speech window size (20 s, step 10 s) was chosen up front, not tuned.
- Only a chain of events is supported (A before B before C). Two unordered events in one query are not.
- `ts_rank_cd` gives equal ranks to many windows when a query has one distinctive word.
- Search quality across a large collection of near-identical videos (Charades) is weak: CLIP at 1 frame per second
  does not tell similar household actions apart.
