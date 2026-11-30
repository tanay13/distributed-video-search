"""Run labelled queries through search and report Recall@K / temporal IoU per query level.

    uv run python -m eval.run_eval --queries eval/data/charades_sta/queries.jsonl eval/queries/*.jsonl \
        --split test --mode both

Query line (README §9), `video` is the FILE NAME because the database's video_id is a new UUID per ingest:
    {"id": "q07", "level": "temporal", "query": "person gets out of a red car and then enters a building",
     "video": "clip42.mp4", "start_sec": 16.0, "end_sec": 38.0}
Optional "plan": a hand-written query plan (same JSON as the planner returns). Experiment C uses it so the
ordered-event arm does not need an API key. Without it the LLM planner is called.

Modes:  frame-only    = the whole query as ONE event, picture only (plain frame search)
        single-event  = the whole query as ONE event, picture + speech fused with the plan's weights
        ordered       = the query planner / the given plan, speech + picture fused, reranked for order
        whole-video   = REFERENCE, not a competitor: it is told the right video and answers "the entire clip".
                        Any real arm must beat it, otherwise a high IoU only means the true span was long.
        all           = run all of them and print them side by side (Experiment C)
        frame-only vs ordered is the comparison the plan asks for; single-event sits between them so that the
        effect of ORDER can be told apart from the effect of adding SPEECH.
--video-given: search only inside the right video ("where in this video?"). Corpus-wide search over similar
videos is hard (Charades-STA was built for locating a moment in a known video); this shows the part order helps.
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


def run(queries: list[dict], search_fn, top_k: int = 10, video_given: bool = False) -> list[dict]:
    """search_fn(query_dict, top_k[, only_video=file name]) -> list[Moment]. One scored row per query."""
    return [metrics.score_query(q, search_fn(q, top_k, only_video=q["video"]) if video_given else search_fn(q, top_k))
            for q in queries]


# ------------------------------------------------------------------ the real search functions

def frame_only_search(q: dict, top_k: int, only_video: str | None = None):
    from vsearch.common.contracts import Event, QueryPlan
    from vsearch.search import service
    plan = QueryPlan([Event(1, q["query"], {"visual": 1.0, "speech": 0.0})], [])
    return service.search_with_plan(q["query"], plan, top_k, only_video=only_video)


def mean_weights(plan_json: dict | None) -> dict[str, float]:
    """Average picture/speech weights of a plan's events; the search defaults when there is no plan."""
    from vsearch.search import settings
    events = (plan_json or {}).get("events") or []
    if not events:
        return {"visual": settings.W_VISUAL, "speech": settings.W_SPEECH}
    return {k: sum(e["weights"][k] for e in events) / len(events) for k in ("visual", "speech")}


def single_event_search(q: dict, top_k: int, only_video: str | None = None):
    """The whole query as one event, with the SAME picture/speech weights the ordered plan uses, so the only
    difference to ordered search is that order between events is ignored."""
    from vsearch.common.contracts import Event, QueryPlan
    from vsearch.search import service
    plan = QueryPlan([Event(1, q["query"], mean_weights(q.get("plan")))], [])
    return service.search_with_plan(q["query"], plan, top_k, only_video=only_video)


def ordered_search(q: dict, top_k: int, only_video: str | None = None):
    from vsearch.search import planner, service
    plan = planner.validate_plan(q["plan"]) if q.get("plan") else planner.plan_query(q["query"])
    return service.search_with_plan(q["query"], plan, top_k, only_video=only_video)


def whole_video_search(q: dict, top_k: int, only_video: str | None = None):
    """Reference baseline: the right video, from 0 s to its end."""
    from types import SimpleNamespace
    from vsearch.common.db import connect
    with connect() as conn:
        row = conn.execute("SELECT video_id, duration_sec FROM videos WHERE filename = %s", (q["video"],)).fetchone()
    if row is None:
        return []
    return [SimpleNamespace(video_id=row[0], filename=q["video"], start_sec=0.0, end_sec=float(row[1]), score=1.0)]


MODES = {"frame-only": frame_only_search, "single-event": single_event_search, "ordered": ordered_search,
         "whole-video": whole_video_search}


# ------------------------------------------------------------------ output

def format_table(results: dict[str, dict[str, dict]]) -> str:
    """results: {mode: {level: aggregate}}"""
    cols = ["n", "recall@1_iou0.5", "recall@5_iou0.5", "recall@5_iou0.3", "video_hit@5", "iou_at_1"]
    lines = [f"{'mode':12} {'level':14} " + " ".join(f"{c:>16}" for c in cols)]
    for mode, per_level in results.items():
        for level in (*LEVELS, "all"):
            if level in per_level:
                a = per_level[level]
                lines.append(f"{mode:12} {level:14} " + " ".join(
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
    ap.add_argument("--mode", choices=(*MODES, "all"), default="all")
    ap.add_argument("--video-given", action="store_true", help="search only inside each query's right video")
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--name", default="run")
    args = ap.parse_args()

    queries = choose(load_queries(args.queries), args.split)
    if not queries:
        sys.exit("no queries after filtering")
    modes = list(MODES) if args.mode == "all" else [args.mode]
    tag = f"{args.split}{'_videogiven' if args.video_given else ''}"
    summary = {}
    for mode in modes:
        rows = run(queries, MODES[mode], args.top_k, args.video_given)
        write_csv(args.out / f"{args.name}_{mode}_{tag}.csv", rows)
        summary[mode] = metrics.aggregate(rows)
    where = "inside the right video" if args.video_given else "across all videos"
    print(f"\n{len(queries)} queries, split={args.split}, top_k={args.top_k}, searching {where}\n")
    print(format_table(summary))
    (args.out / f"{args.name}_{tag}_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"\nper-query CSVs and the summary are in {args.out}")


if __name__ == "__main__":
    main()
