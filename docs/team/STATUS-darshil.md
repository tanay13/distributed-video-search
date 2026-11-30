# Status: Darshil (Search)

_Only Darshil (and Darshil's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-12-05_

## Current task
- Docs (branch darshil/docs-search): `docs/areas/search.md` written, `experiments/temporal/README.md` points to Experiment C.
- Next: report section; the real planner check once an API key exists.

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
- Charades baseline (150 clips indexed, 446 simple queries, corpus-wide, picture only): right video in top 5 = 11%, Recall@1 IoU0.5 = 1.8%
  (chance for video@5 is 3.3%). With the right video given, search beats a random window on mean IoU (0.31 vs 0.22) and Recall@1 IoU0.3
  (45% vs 33%). Charades-STA is built for locating a moment in a known video, not for searching a collection.
- Lectures: `python -m eval.lectures` downloads 3 MIT OpenCourseWare lectures (6.006 Spring 2020 L1+L2, 6.172 Fall 2018 L1; 2.6 h, 366 MB)
  from the Internet Archive, CC BY-NC-SA, checked against the archive's size + SHA-1. Attribution is written to `eval/data/lectures/ATTRIBUTION.txt`
  and must be cited in the report. Whisper small on CPU took 7-15 s per 30 s segment (0.25-0.5x real time).
- Labelled queries: `eval/queries/darshil.jsonl` = 12 lecture queries (speech-based, each with a hand-written plan so no API key is needed). Times come
  from Whisper piece boundaries and are drafts until checked by watching. `python -m eval.charades_levels` builds 40 temporal ("A and then B",
  truth = start of A to end of B) and 40 compositional ("A while B", truth = overlap) queries for the Charades clips from Charades' own timed action
  annotations, one pair per video, fixed seed; output is git-ignored (licence).
- Harness: modes `frame-only` (picture only), `single-event` (whole query, picture+speech with the plan's weights), `ordered`, and `whole-video`
  (REFERENCE: told the right video, answers the whole clip). `--video-given` searches only inside the right video (`search_with_plan(only_video=...)`,
  a file-name filter in `retrieve.*` SQL). Found and fixed a flaw in my own ground truth: Charades temporal spans covered a median 75% of the clip,
  so returning the whole video scored well; `eval.charades_levels` now keeps spans <= 40% of the clip (29 temporal + 40 compositional queries).
  Lecture ranges re-cut to the exact sentences (15-40 s simple/compositional, true A-to-B span for temporal); still need checking by watching.
- Speech windows: `db/migrations/302_speech_windows.sql` (`speech_windows`: overlapping ~20 s windows, stride 10 s, with a GIN full-text index).
  `build_timeline` rebuilds them with the timeline (so new videos get them from the READY hook; existing videos were backfilled by calling it again).
  `retrieve.transcripts` ranks windows (falls back to single pieces if none match); `SPEECH_WINDOWS=false` restores the old behaviour.
  Lecture smoke test, 12 queries, windows off -> on, ordered arm: temporal Recall@1 IoU0.5 0.00 -> 0.75 (mean IoU 0.03 -> 0.62; whole-video reference 0.16),
  compositional 0.00 -> 0.25 (mean IoU 0.12 -> 0.29). Caveats: n=4 per level, times not yet verified, window size fixed a priori (20/10 s, not tuned),
  and the queries paraphrase the transcript's own words, which favours text search.
- Experiment C (frame-only vs single-event vs ordered, plus a whole-video reference), run with `python -m eval.experiment_c`: per level n, Recall@1/5 at IoU 0.5
  with 95% Wilson intervals, mean IoU, paired win/loss counts; searching all videos and inside the right video; hand-written plans so no API key.
  Test split: 227 simple / 25 compositional / 12 temporal. Result is MIXED (pooled val+test, nothing was tuned on val):
  * lectures, temporal (speech, A and B minutes apart): ordered Recall@1 IoU0.5 = 3/4 across all videos (0/4 for frame-only and single-event), mean IoU 0.62 vs 0.00 / 0.04
  * Charades temporal (two short actions in a 30 s clip): ordered does NOT help; inside the right video 2/29 vs 8/29 for frame-only
  * simple and compositional: arms are identical on Charades (one-event plans); speech helps lectures (single-event/ordered 2/4 vs 0/4 compositional)
  * searching all 150 Charades videos is near zero for every arm (right video in top 5: about 5-12%); Charades-STA is a localisation benchmark
  Caveats: lecture n is 4 per level (1 temporal query in the test split), lecture queries paraphrase transcript words, Charades truth comes from Charades' action labels.
- Docs: `docs/areas/search.md` (contracts, how a query is answered, settings, tables, evaluation, Experiment C findings, known limits).

- matplotlib: not a project dependency. Plots: `uv run --with matplotlib python -m eval.experiment_c ...` (no pyproject/uv.lock change; adding it to
  the lock with my uv rewrote torch's platform markers, so I did not send a [contract] PR).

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
- Smoke results (not final; lecture times unverified): speech finds the right lecture (video-hit@5 = 1.0 vs 0.5 picture-only) but returns one 2-3 s sentence,
  so IoU with a 30 s range stays low. On Charades inside the right video, ordered search does not beat frame-only (R@1 IoU0.5 0.06 vs 0.24).
- everyone: speed tip for Windows/Docker Desktop: `localhost` costs 2 s per connection (IPv6 tried first). Use `POSTGRES_HOST=127.0.0.1` and
  `S3_ENDPOINT_URL=http://127.0.0.1:9000`: ingesting 150 clips went from ~90 s each to ~0.2 s each.
- everyone: the Charades data in `eval/data/` is licensed for non-commercial research and must not be shared or committed. Run the script yourself
  (same seed = same subset). Queries use `"video": "<id>.mp4"` (the filename), because `video_id` in the database is a new UUID per ingest.
- aditya (FYI, no action needed): scene detection costs about 4.7 s per segment in fixed overhead (child process start), so 30 s segments
  spend most of their scene time on startup (measured on 10 clips). Might be worth batching if indexing time matters.
- aditya: thanks for the scenes note and the flat-score observation; handled in `service.event_hits` (flat pictures -> speech spans set the bounds).
