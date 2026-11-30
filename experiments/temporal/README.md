# Experiment C: temporal search (Darshil)

Plain frame search versus ordered-event search, Recall@K and overlap with the true time range, per query level
(README §9). The code lives in `eval/` so it can share the metrics and the query files with the other experiments:

```bash
uv run python -m eval.experiment_c --queries eval/queries/darshil.jsonl \
    eval/data/charades_sta/queries.jsonl eval/data/charades_sta/queries_levels.jsonl --split test
```

Output (git-ignored): `eval/data/results/exp_c/` with `table.md`, `results.json`, per-query CSVs and plots
(plots need `matplotlib`: run with `uv run --with matplotlib python -m eval.experiment_c ...`, no dependency change). How to get the data, what the arms are and what we found: `docs/areas/search.md`.
