"""Run labelled queries through search and report Recall@K / temporal IoU per query level.

    uv run python -m eval.run_eval --queries eval/data/charades_sta/queries.jsonl eval/queries/*.jsonl \
        --split test --mode both

Query line (README §9), `video` is the FILE NAME because the database's video_id is a new UUID per ingest:
    {"id": "q07", "level": "temporal", "query": "person gets out of a red car and then enters a building",
     "video": "clip42.mp4", "start_sec": 16.0, "end_sec": 38.0}
Optional "plan": a hand-written query plan (same JSON as the planner returns). Experiment C uses it so the
ordered-event arm does not need an API key. Without it the LLM planner is called.

Modes:  frame-only  = the whole query as ONE event, picture only (plain frame search)
        ordered     = the query planner / the given plan, speech + picture fused, reranked for order
        both        = run both and print them side by side (Experiment C)
Videos are split into val / test by file name (eval.metrics.split_of): tune on val, report on test.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

from eval import metrics

DEFAULT_OUT = Path(__file__).resolve().parent / "data" / "results"
REQUIRED = ("id", "level", "query", "video", "start_sec", "end_sec")
LEVELS = ("simple", "compositional", "temporal")


def load_queries(paths: list[Path]) -> list[dict]:
    queries, seen = [], set()
    for path in paths:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            q = json.loads(line)
            missing = [k for k in REQUIRED if k not in q]
            if missing:
                raise ValueError(f"{path}:{n}: missing {missing}")
            if q["level"] not in LEVELS:
                raise ValueError(f"{path}:{n}: level must be one of {LEVELS}, got {q['level']!r}")
            if not q["end_sec"] > q["start_sec"] >= 0:
                raise ValueError(f"{path}:{n}: need 0 <= start_sec < end_sec")
            if q["id"] in seen:
                raise ValueError(f"{path}:{n}: duplicate id {q['id']!r}")
            seen.add(q["id"])
            queries.append(q)
    return queries


def choose(queries: list[dict], split: str) -> list[dict]:
    return queries if split == "all" else [q for q in queries if metrics.split_of(q["video"]) == split]


def run(queries: list[dict], search_fn, top_k: int = 10) -> list[dict]:
    """search_fn(query_dict, top_k) -> list[Moment]. Returns one scored row per query."""
    return [metrics.score_query(q, search_fn(q, top_k)) for q in queries]


# ------------------------------------------------------------------ the real search functions

def frame_only_search(q: dict, top_k: int):
    from vsearch.common.contracts import Event, QueryPlan
    from vsearch.search import service
    return service.search_with_plan(q["query"], QueryPlan([Event(1, q["query"], {"visual": 1.0, "speech": 0.0})], []), top_k)


def ordered_search(q: dict, top_k: int):
    from vsearch.search import planner, service
    plan = planner.validate_plan(q["plan"]) if q.get("plan") else planner.plan_query(q["query"])
    return service.search_with_plan(q["query"], plan, top_k)


MODES = {"frame-only": frame_only_search, "ordered": ordered_search}


# ------------------------------------------------------------------ output

def format_table(results: dict[str, dict[str, dict]]) -> str:
    """results: {mode: {level: aggregate}}"""
    cols = ["n", "recall@1_iou0.5", "recall@5_iou0.5", "recall@5_iou0.3", "video_hit@5", "iou_at_1"]
    lines = [f"{'mode':11} {'level':14} " + " ".join(f"{c:>16}" for c in cols)]
    for mode, per_level in results.items():
        for level in (*LEVELS, "all"):
            if level in per_level:
                a = per_level[level]
                lines.append(f"{mode:11} {level:14} " + " ".join(
                    f"{a[c]:>16d}" if c == "n" else f"{a[c]:>16.3f}" for c in cols))
    return "\n".join(lines)


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--queries", nargs="+", type=Path, required=True)
    ap.add_argument("--split", choices=("val", "test", "all"), default="all")
    ap.add_argument("--mode", choices=("frame-only", "ordered", "both"), default="both")
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--name", default="run")
    args = ap.parse_args()

    queries = choose(load_queries(args.queries), args.split)
    if not queries:
        sys.exit("no queries after filtering")
    modes = list(MODES) if args.mode == "both" else [args.mode]
    summary = {}
    for mode in modes:
        rows = run(queries, MODES[mode], args.top_k)
        write_csv(args.out / f"{args.name}_{mode}_{args.split}.csv", rows)
        summary[mode] = metrics.aggregate(rows)
    print(f"\n{len(queries)} queries, split={args.split}, top_k={args.top_k}\n")
    print(format_table(summary))
    (args.out / f"{args.name}_{args.split}_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"\nper-query CSVs and the summary are in {args.out}")


if __name__ == "__main__":
    main()
