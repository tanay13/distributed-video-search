"""Temporal reranker (D5): pick, for each ordered query, the timestamps t1 < t2 < ... that fit the plan.

Pure functions, no DB. Input is the candidate frames found for each event, output is a list of Moments.

For a plan "event 1, then event 2, then event 3" we choose one candidate per event so that
  - they are in the same video and strictly in order (t1 < t2 < t3),
  - each consecutive pair is at most `max_gap_sec` apart (from the plan's relations),
  - the total  sum(score_i) - lam * sum(gap_i)  is as large as possible.
Dynamic programming over the chain: best[k][c] = score(c) + max over earlier candidates p of
best[k-1][p] - lam * (t_c - t_p).  Cost is O(sum of candidates^2), tiny for ~50 candidates per event.
"""
from vsearch.common.contracts import Moment, QueryPlan
from vsearch.search import settings

# A candidate is (video_id, filename, timestamp_sec, score), the same tuple shape retrieve.* returns.


def chain_order(plan: QueryPlan) -> list[int]:
    """Event ids in the order they must happen. Raises ValueError if the relations are not one chain."""
    ids = [e.id for e in plan.events]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate event ids")
    if len(ids) == 1 and not plan.relations:
        return ids
    if len(plan.relations) != len(ids) - 1:
        raise ValueError("relations must link all events into one chain")
    nxt, has_before = {}, set()
    for r in plan.relations:
        if r.before not in ids or r.after not in ids or r.before in nxt or r.after in has_before:
            raise ValueError("relations must form a single chain over the plan's events")
        nxt[r.before] = r.after
        has_before.add(r.after)
    starts = [i for i in ids if i not in has_before]
    if len(starts) != 1:
        raise ValueError("relations contain a cycle or several chains")
    order = [starts[0]]
    while order[-1] in nxt:
        order.append(nxt[order[-1]])
    if len(order) != len(ids):
        raise ValueError("relations contain a cycle")
    return order


def rerank(plan: QueryPlan, candidates: dict[int, list[tuple]], *, lam: float | None = None,
           pad: float | None = None, frame_len: float | None = None, top_n: int | None = None) -> list[Moment]:
    """candidates: {event_id: [(video_id, filename, t, score), ...]}. Returns Moments, best first.

    Each Moment spans [t_first - pad, t_last + frame_len + pad]; its score is the DP objective value.
    Overlapping answers in the same video are collapsed to the best one.
    """
    lam = settings.RERANK_LAMBDA if lam is None else lam
    pad = settings.RERANK_PAD_SEC if pad is None else pad
    frame_len = settings.FRAME_LEN_SEC if frame_len is None else frame_len

    order = chain_order(plan)
    gap_limit = {(r.before, r.after): r.max_gap_sec for r in plan.relations}

    # best[i][j] = (objective, previous index in stage i-1, first timestamp of the chain)
    best: list[list[tuple[float, int | None, float]]] = []
    for stage, ev in enumerate(order):
        cands = candidates.get(ev, [])
        row = []
        for video, _, t, s in cands:
            if stage == 0:
                row.append((s, None, t))
                continue
            limit = gap_limit[(order[stage - 1], ev)]
            choice = None
            for j, (pv, _, pt, _) in enumerate(candidates.get(order[stage - 1], [])):
                gap = t - pt
                if pv != video or gap <= 0 or gap > limit or best[stage - 1][j] is None:
                    continue
                val = best[stage - 1][j][0] + s - lam * gap
                if choice is None or val > choice[0]:
                    choice = (val, j, best[stage - 1][j][2])
            row.append(choice)               # None = no valid predecessor, this candidate is unusable
        best.append(row)

    last = order[-1]
    answers = []
    for j, (video, filename, t_last, _) in enumerate(candidates.get(last, [])):
        if best[-1][j] is not None:
            val, _, t_first = best[-1][j]
            answers.append(Moment(video, filename, max(0.0, t_first - pad), t_last + frame_len + pad, val))
    answers.sort(key=lambda m: (-m.score, m.video_id, m.start_sec))

    kept: list[Moment] = []
    for m in answers:                        # drop answers that overlap a better one in the same video
        if all(k.video_id != m.video_id or m.end_sec <= k.start_sec or m.start_sec >= k.end_sec for k in kept):
            kept.append(m)
    return kept[:top_n] if top_n else kept
