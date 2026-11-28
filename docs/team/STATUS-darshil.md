# Status: Darshil (Search)

_Only Darshil (and Darshil's Claude) edits this file. Everyone reads all three STATUS files at the start of a session._
_Last updated: 2026-11-28_

## Current task
- Speech retrieval + fusion (branch darshil/speech-retrieval). Next: timeline, then query planner.
- Still to do: pick the eval dataset and start eval/queries/darshil.jsonl

## Done
- D1 search package: merged (PR #3)
- D5 temporal reranker: merged (PR #4)
- Speech retrieval: `retrieve.transcripts`, `fusion.fuse`, wired into `service.search`; tests in `tests/search/` (SQL not yet run against a real Postgres)
- D5: `search/rerank.py` (`chain_order`, `rerank`), 12 tests in `tests/search/test_rerank.py`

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
