"""Evaluation metrics. Pure functions, no database: tests feed them hand-made results.

A query has one ground-truth moment: a video (by file name) and [start_sec, end_sec]. Search returns a ranked
list of Moments. Following the Charades-STA convention:
  - temporal IoU = overlap / union of two time ranges (0 if they are in different videos)
  - Recall@K at IoU t = share of queries where ANY of the top K results has IoU >= t with the truth
  - video hit@K       = share where any top-K result is in the right video (ignores the time range)
  - mIoU@1            = mean IoU of the top result
"""
import hashlib
from collections import defaultdict

IOU_THRESHOLDS = (0.3, 0.5)
KS = (1, 5, 10)


def iou(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    union = (a_end - a_start) + (b_end - b_start) - inter
    return inter / union if union > 0 else 0.0


def result_ious(query: dict, moments) -> list[float]:
    """IoU of each returned moment (in rank order) with the query's ground truth."""
    return [iou(m.start_sec, m.end_sec, query["start_sec"], query["end_sec"])
            if m.filename == query["video"] else 0.0
            for m in moments]


def score_query(query: dict, moments) -> dict:
    """One row of per-query numbers."""
    ious = result_ious(query, moments)
    row = {"id": query["id"], "level": query["level"], "n_results": len(moments),
           "iou_at_1": ious[0] if ious else 0.0}
    for k in KS:
        top = ious[:k]
        row[f"video_hit@{k}"] = any(m.filename == query["video"] for m in moments[:k])
        for t in IOU_THRESHOLDS:
            row[f"recall@{k}_iou{t}"] = any(i >= t for i in top)
    return row


def split_of(video: str, val_fraction: float = 0.5, seed: str = "vsearch") -> str:
    """'val' (tune settings on this) or 'test' (report on this). Decided per VIDEO, never per query, because
    queries about the same video share its content. Stable: depends only on the file name and seed."""
    h = int(hashlib.sha256(f"{seed}:{video}".encode()).hexdigest(), 16) % 10_000
    return "val" if h < val_fraction * 10_000 else "test"


def aggregate(rows: list[dict]) -> dict[str, dict]:
    """Per level plus 'all': query count and the mean of every metric column."""
    groups = defaultdict(list)
    for r in rows:
        groups[r["level"]].append(r)
        groups["all"].append(r)
    out = {}
    for level, rs in groups.items():
        cols = [c for c in rs[0] if c.startswith(("recall@", "video_hit@", "iou_at_1"))]
        out[level] = {"n": len(rs), **{c: sum(float(r[c]) for r in rs) / len(rs) for c in cols}}
    return out
