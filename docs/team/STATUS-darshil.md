# Status: Darshil (Search)

_Only Darshil (and Darshil's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-29_

## Current task
- Timeline (branch darshil/timeline). Next: query planner, then evaluation harness.
- Still to do: pick the eval dataset and start eval/queries/darshil.jsonl

## Done
- Search package: `search/retrieve.py` + `service.py`, tests with fakes (merged)
- Temporal reranker: `search/rerank.py` (`chain_order`, `rerank`), tests (merged)
- Speech retrieval + fusion: `retrieve.transcripts`, `fusion.fuse`, wired into `service.search` (merged).
  The transcript SQL has not yet been run against a real Postgres.
- Timeline: migration `db/migrations/301_timeline.sql`, `search/timeline.py::build_timeline` (merge frames into visual
  intervals, join speech pieces cut by a segment boundary). Tested with a fake connection; SQL not yet run on real Postgres.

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
-
