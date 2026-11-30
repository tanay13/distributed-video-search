"""Build compositional and temporal queries for the Charades clips from Charades' own action annotations.

    uv run python -m eval.charades_levels            # writes eval/data/charades_sta/queries_levels.jsonl

Charades labels every video with timed actions ("c092 11.90 21.20" = class, start, end). From those we get
ground truth that people already annotated, for the two query levels Charades-STA does not have:
  temporal       "a person opening a door and then walking through a doorway"
                 truth = from the start of action A to the end of action B (B starts after A ends, within MAX_GAP_SEC)
  compositional  "a person holding a laptop while sitting in a chair"
                 truth = the time both actions overlap (at least MIN_OVERLAP_SEC)
One pair per video, chosen with a fixed seed, so every teammate gets the same file. Each temporal query carries a
hand-written plan (two events, one ordering relation) so the ordered-event arm of Experiment C needs no API key;
each compositional query carries a one-event plan. Output is git-ignored (Charades licence).
"""
import argparse
import csv
import io
import json
import random
import zipfile
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent / "data" / "charades_sta"
MAX_GAP_SEC = 10.0       # temporal: B starts at most this long after A ends
MIN_DUR_SEC = 2.0        # both actions at least this long
MIN_OVERLAP_SEC = 2.0    # compositional: actions overlap at least this long
PLAN_SLACK_SEC = 15.0    # the hand-written plan allows this much more than the true gap
# The true span may cover at most this share of the clip. Otherwise "return the whole video" scores well on IoU
# without finding anything (with spans from the first action's start to the second's end, the median was 75%).
MAX_SPAN_FRAC = 0.4


def parse_actions(field: str) -> list[tuple[str, float, float]]:
    """'c092 11.90 21.20;c147 0.00 12.60' -> [(class, start, end), ...] sorted by start."""
    out = []
    for part in field.split(";"):
        if part.strip():
            c, s, e = part.split()
            out.append((c, float(s), float(e)))
    return sorted(out, key=lambda a: (a[1], a[2], a[0]))


def phrase(class_name: str) -> str:
    """'Holding a laptop' -> 'a person holding a laptop'; 'Someone is awakening' -> 'a person is awakening'."""
    text = class_name.strip()
    low = text[0].lower() + text[1:]
    if low.lower().startswith("someone is "):
        return "a person is " + low[len("someone is "):]
    return "a person " + low


def tail(p: str) -> str:
    """The part of a phrase after the subject, for joining: 'a person is eating' -> 'eating'."""
    t = p.replace("a person ", "", 1)
    return t[3:] if t.startswith("is ") else t


def sequential_pairs(actions, max_gap: float = MAX_GAP_SEC, min_dur: float = MIN_DUR_SEC):
    """(A, B) where B starts at or after A's end, within max_gap, different classes, both long enough."""
    return [(a, b) for i, a in enumerate(actions) for b in actions[i + 1:]
            if a[0] != b[0] and b[1] >= a[2] and b[1] - a[2] <= max_gap
            and a[2] - a[1] >= min_dur and b[2] - b[1] >= min_dur]


def simultaneous_pairs(actions, min_overlap: float = MIN_OVERLAP_SEC):
    """(A, B) overlapping in time for at least min_overlap seconds, different classes."""
    return [(a, b) for i, a in enumerate(actions) for b in actions[i + 1:]
            if a[0] != b[0] and min(a[2], b[2]) - max(a[1], b[1]) >= min_overlap]


def temporal_query(qid: str, video: str, a, b, classes: dict) -> dict:
    pa, pb = phrase(classes[a[0]]), phrase(classes[b[0]])
    gap = b[1] - a[2]
    return {"id": qid, "level": "temporal", "query": f"{pa} and then {tail(pb)}",
            "video": f"{video}.mp4", "start_sec": a[1], "end_sec": b[2],
            "plan": {"events": [{"id": 1, "description": pa, "weights": {"visual": 1.0, "speech": 0.0}},
                                {"id": 2, "description": pb, "weights": {"visual": 1.0, "speech": 0.0}}],
                     "relations": [{"before": 1, "after": 2, "max_gap_sec": round(gap + PLAN_SLACK_SEC, 1)}]}}


def compositional_query(qid: str, video: str, a, b, classes: dict) -> dict:
    pa, pb = phrase(classes[a[0]]), phrase(classes[b[0]])
    text = f"{pa} while {tail(pb)}"
    return {"id": qid, "level": "compositional", "query": text, "video": f"{video}.mp4",
            "start_sec": max(a[1], b[1]), "end_sec": min(a[2], b[2]),
            "plan": {"events": [{"id": 1, "description": text, "weights": {"visual": 1.0, "speech": 0.0}}],
                     "relations": []}}


def build(rows: dict, classes: dict, videos: list[str], seed: int = 0, n_each: int = 40,
          max_span_frac: float = MAX_SPAN_FRAC) -> list[dict]:
    """Up to n_each temporal and n_each compositional queries, at most one of each per video.
    Pairs whose true span is longer than max_span_frac of the clip are skipped (see MAX_SPAN_FRAC)."""
    rng = random.Random(seed)
    temporal, compositional = [], []
    for v in sorted(videos):
        acts = parse_actions(rows[v]["actions"])
        limit = max_span_frac * float(rows[v]["length"])
        seq = [(a, b) for a, b in sequential_pairs(acts) if b[2] - a[1] <= limit]
        sim = [(a, b) for a, b in simultaneous_pairs(acts) if min(a[2], b[2]) - max(a[1], b[1]) <= limit]
        if seq:
            temporal.append((v, rng.choice(seq)))
        if sim:
            compositional.append((v, rng.choice(sim)))
    rng.shuffle(temporal)
    rng.shuffle(compositional)
    out = [temporal_query(f"ct{i:03d}", v, a, b, classes) for i, (v, (a, b)) in enumerate(temporal[:n_each], 1)]
    out += [compositional_query(f"cc{i:03d}", v, a, b, classes)
            for i, (v, (a, b)) in enumerate(compositional[:n_each], 1)]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="folder written by eval.charades_sta")
    ap.add_argument("--per-level", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    with zipfile.ZipFile(args.dir / "Charades_annotations.zip") as z:
        classes = dict(l.strip().split(" ", 1) for l in z.read("Charades/Charades_v1_classes.txt").decode().splitlines()
                       if l.strip())
        rows = {r["id"]: r for r in csv.DictReader(io.StringIO(z.read("Charades/Charades_v1_test.csv").decode()))}
    videos = [p.stem for p in (args.dir / "videos").glob("*.mp4")]
    queries = build(rows, classes, videos, args.seed, args.per_level)
    path = args.dir / "queries_levels.jsonl"
    path.write_text("".join(json.dumps(q) + "\n" for q in queries), encoding="utf-8")
    kinds = {k: sum(q["level"] == k for q in queries) for k in ("temporal", "compositional")}
    print(f"truth spans are at most {MAX_SPAN_FRAC:.0%} of each clip")
    print(f"wrote {len(queries)} queries to {path}: {kinds}")


if __name__ == "__main__":
    main()
