"""Experiment C: plain frame search versus ordered-event search (README §9).

    uv run python -m eval.experiment_c --queries eval/queries/darshil.jsonl \
        eval/data/charades_sta/queries.jsonl eval/data/charades_sta/queries_levels.jsonl --split test

Runs every arm of eval.run_eval on the chosen split, twice (searching ALL videos, and searching INSIDE the right
video), and writes to eval/data/results/exp_c/:
  results.json   all numbers          table.md   the tables below          per_query_*.csv   one row per query
  plot_*.png     bar charts (only if matplotlib is installed)
Reported per query level: n, Recall@1 and Recall@5 at IoU 0.5 with a 95% Wilson interval, mean IoU of the top
result, and for the main comparison a paired win/loss count (same queries, ordered vs each other arm), since
with small samples a bare percentage hides how little it takes to move.

Queries without a hand-written plan get a one-event plan with the default weights, so nothing calls the LLM
planner: the experiment needs no API key and is repeatable.
"""
import argparse
import json
import math
from pathlib import Path

from eval import metrics, run_eval

ARMS = list(run_eval.MODES)                     # frame-only, single-event, ordered, whole-video
MAIN = "ordered"
COMPARE = ("frame-only", "single-event", "whole-video")
LEVELS = run_eval.LEVELS
DEFAULT_OUT = Path(__file__).resolve().parent / "data" / "results" / "exp_c"


# ------------------------------------------------------------------ pure statistics (tested)

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes in n trials. (0, 1) when n == 0."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def paired(rows_a: list[dict], rows_b: list[dict], col: str) -> dict:
    """Same queries, two arms: how many did only A get right, only B, both, neither."""
    b_by_id = {r["id"]: r for r in rows_b}
    out = {"a_only": 0, "b_only": 0, "both": 0, "neither": 0}
    for r in rows_a:
        a, b = bool(r[col]), bool(b_by_id[r["id"]][col])
        out["both" if a and b else "a_only" if a else "b_only" if b else "neither"] += 1
    return out


def with_plans(queries: list[dict]) -> list[dict]:
    """Give every query a plan so the planner (and an API key) is never needed."""
    w = run_eval.mean_weights(None)
    return [q if q.get("plan") else
            {**q, "plan": {"events": [{"id": 1, "description": q["query"], "weights": dict(w)}], "relations": []}}
            for q in queries]


def summarize(rows_by_arm: dict[str, list[dict]]) -> dict:
    """{arm: {level: {n, r1_iou5: (rate, lo, hi), r5_iou5: (...), miou, video_hit5}}}"""
    out = {}
    for arm, rows in rows_by_arm.items():
        out[arm] = {}
        for level in (*LEVELS, "all"):
            rs = rows if level == "all" else [r for r in rows if r["level"] == level]
            if not rs:
                continue
            n = len(rs)
            k1 = sum(bool(r["recall@1_iou0.5"]) for r in rs)
            k5 = sum(bool(r["recall@5_iou0.5"]) for r in rs)
            out[arm][level] = {
                "n": n, "r1_iou5": (k1 / n, *wilson(k1, n)), "r5_iou5": (k5 / n, *wilson(k5, n)),
                "miou": sum(r["iou_at_1"] for r in rs) / n,
                "video_hit5": sum(bool(r["video_hit@5"]) for r in rs) / n}
    return out


# ------------------------------------------------------------------ output

def cell(t: tuple) -> str:
    return f"{t[0]:.2f} [{t[1]:.2f}-{t[2]:.2f}]"


def markdown(title: str, summary: dict, rows_by_arm: dict) -> str:
    lines = [f"### {title}", "",
             "| level | arm | n | Recall@1 (IoU>=0.5) | Recall@5 (IoU>=0.5) | mean IoU of top result | right video in top 5 |",
             "|---|---|---|---|---|---|---|"]
    for level in (*LEVELS, "all"):
        for arm in ARMS:
            s = summary.get(arm, {}).get(level)
            if s:
                lines.append(f"| {level} | {arm} | {s['n']} | {cell(s['r1_iou5'])} | {cell(s['r5_iou5'])} | "
                             f"{s['miou']:.2f} | {s['video_hit5']:.2f} |")
    lines += ["", f"Paired, Recall@1 at IoU 0.5: `{MAIN}` only / other only / both / neither (same queries)", "",
              "| level | vs | ordered only | other only | both | neither |", "|---|---|---|---|---|---|"]
    for level in LEVELS:
        for other in COMPARE:
            a = [r for r in rows_by_arm[MAIN] if r["level"] == level]
            b = [r for r in rows_by_arm[other] if r["level"] == level]
            if a:
                p = paired(a, b, "recall@1_iou0.5")
                lines.append(f"| {level} | {other} | {p['a_only']} | {p['b_only']} | {p['both']} | {p['neither']} |")
    return "\n".join(lines) + "\n"


def plot(summary: dict, title: str, path: Path) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    levels = [lv for lv in LEVELS if any(lv in summary[a] for a in ARMS)]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    width = 0.8 / len(ARMS)
    for ax, key, name in ((axes[0], "r1_iou5", "Recall@1 (IoU >= 0.5)"), (axes[1], "r5_iou5", "Recall@5 (IoU >= 0.5)")):
        for i, arm in enumerate(ARMS):
            xs, ys, lo, hi = [], [], [], []
            for j, lv in enumerate(levels):
                s = summary[arm].get(lv)
                if s:
                    xs.append(j + i * width); ys.append(s[key][0])
                    lo.append(max(0.0, s[key][0] - s[key][1])); hi.append(max(0.0, s[key][2] - s[key][0]))   # rounding can give -1e-16
            ax.bar(xs, ys, width, yerr=[lo, hi], capsize=2, label=arm)
        ax.set_xticks([j + width * (len(ARMS) - 1) / 2 for j in range(len(levels))])
        ax.set_xticklabels([f"{lv}\n(n={summary[MAIN][lv]['n']})" for lv in levels])
        ax.set_title(name); ax.set_ylim(0, 1)
    axes[0].set_ylabel("share of queries (bars: 95% interval)")
    axes[1].legend(fontsize=8)
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--queries", nargs="+", type=Path, required=True)
    ap.add_argument("--split", choices=("val", "test", "all"), default="test")
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    queries = with_plans(run_eval.choose(run_eval.load_queries(args.queries), args.split))
    args.out.mkdir(parents=True, exist_ok=True)
    counts = {lv: sum(q["level"] == lv for q in queries) for lv in LEVELS}
    print(f"split={args.split}: {len(queries)} queries {counts}", flush=True)

    report, results = [f"## Experiment C, split = {args.split}", f"Queries per level: {counts}", ""], {}
    for video_given in (False, True):
        tag = "inside_right_video" if video_given else "all_videos"
        rows_by_arm = {arm: run_eval.run(queries, run_eval.MODES[arm], args.top_k, video_given) for arm in ARMS}
        for arm, rows in rows_by_arm.items():
            run_eval.write_csv(args.out / f"per_query_{args.split}_{tag}_{arm}.csv", rows)
        summary = summarize(rows_by_arm)
        results[tag] = summary
        title = f"{args.split} split, searching {'inside the right video' if video_given else 'all videos'}"
        report.append(markdown(title, summary, rows_by_arm))
        made = plot(summary, title, args.out / f"plot_{args.split}_{tag}.png")
        print(f"\n{report[-1]}", flush=True)
        if not made:
            print("(matplotlib not installed: no plot)")
    (args.out / "table.md").write_text("\n".join(report), encoding="utf-8")
    (args.out / "results.json").write_text(json.dumps({"split": args.split, "counts": counts, **results}, indent=1),
                                           encoding="utf-8")
    print(f"written to {args.out}")


if __name__ == "__main__":
    main()
