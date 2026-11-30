# Status: Darshil (Search)

_Only Darshil (and Darshil's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-29_

## Current task
- Index the 150 Charades clips (needs MinIO + worker) and run the eval harness for real. Then lectures, hand-labelled queries
  with plans, and Experiment C.
- Still to do: pick lectures and start eval/queries/darshil.jsonl (aditya is waiting on the dataset for his queries)

## Done
- Search package: `search/retrieve.py` + `service.py`, tests with fakes (merged)
- Temporal reranker: `search/rerank.py` (`chain_order`, `rerank`), tests (merged)
- Speech retrieval + fusion: `retrieve.transcripts`, `fusion.fuse`, wired into `service.search` (merged).
  Checked on real Postgres (docker): found and fixed a bug where all query words had to match; now any word matches.
- Timeline: migration `db/migrations/301_timeline.sql`, `search/timeline.py::build_timeline` (merge frames into visual
  intervals, join speech pieces cut by a segment boundary). Migration applied and build_timeline checked on real Postgres (idempotent, boundary pieces joined).
- Query planner: `search/planner.py` (`plan_query`, `validate_plan`, `default_plan`). Claude call with a JSON schema, strict validation,
  one-event fallback on any failure, in-memory cache by query hash. Tested with a fake client; no real API call made yet (needs ANTHROPIC_API_KEY).
- Integration: `service.search` = plan -> per-event retrieve + fuse -> group (one event) or rerank (ordered events); falls back to a
  single-event search if no ordered match. `service.search_with_plan(query, plan)` lets experiments force a plan (frame-only vs ordered).
  Speech decides the moment's bounds when the picture is flat (aditya's observation). Fake-DB tests only; not yet run on real data.
- Coarse-to-fine: `retrieve.frames_in_top_scenes` (best scenes by mean embedding, then frames inside them) and `retrieve.visual_candidates`
  (falls back to all frames when no scenes). `COARSE_TO_FINE=false` turns it off, `CANDIDATE_SCENES` sets the width.
  SQL checked on real Postgres with synthetic scenes (docker). Not yet tried on a real indexed video.
- Eval harness: `python -m eval.run_eval --queries <jsonl...> --split val|test|all --mode frame-only|ordered|both`. Recall@K at IoU 0.3/0.5,
  video-hit@K, mIoU@1, per level (simple / compositional / temporal). Videos are split val/test by file name (50/50, stable) so settings
  are tuned on val and reported on test. A query may carry a hand-written `plan` so the ordered arm needs no API key.
- Laptop timing (i7-12650H, RTX 3050 Ti 4 GB): CLIP 100 frames/s on GPU, 26 on CPU; Whisper small on CPU 0.14x real time on clear speech;
  scene detection 0.16 s per video-second (about 4.7 s fixed cost per segment: child process start).
- Charades-STA download: `python -m eval.charades_sta [--dry-run] [--videos N]` fetches only the chosen videos from the 16 GB archive
  by HTTP range requests. Default 150 videos = 1.24 h, 446 simple queries, 251 MB (downloaded locally on 2026-11-29). Output goes to git-ignored `eval/data/charades_sta/`.
  Licence is non-commercial research use, no redistribution: that data must never be committed.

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
-

## Notes for teammates
- everyone: the Charades data in `eval/data/` is licensed for non-commercial research and must not be shared or committed. Run the script yourself
  (same seed = same subset). Queries use `"video": "<id>.mp4"` (the filename), because `video_id` in the database is a new UUID per ingest.
- aditya (FYI, no action needed): scene detection costs about 4.7 s per segment in fixed overhead (child process start), so 30 s segments
  spend most of their scene time on startup (measured on 10 clips). Might be worth batching if indexing time matters.
- aditya: thanks for the scenes note and the flat-score observation; handled in `service.event_hits` (flat pictures -> speech spans set the bounds).
