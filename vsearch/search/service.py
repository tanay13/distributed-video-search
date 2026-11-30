"""Contract: search(query, top_k=5) -> list[Moment]. Read-only.

How it works:
  1. plan:     the query planner splits the query into events (+ "A before B within N s" relations).
               If it cannot, the whole query is one event.
  2. retrieve: for each event, embed its description with CLIP and fetch the closest frames (coarse-to-fine:
               best scenes first, then frames inside them); also fetch transcript pieces that match its words.
  3. fuse:     score = w_visual * CLIP similarity + w_speech * text rank, using that event's weights.
  4. combine:  one event   -> group nearby hits into moments (start -> end).
               several     -> the temporal reranker keeps only chains that happen in order and close together.
  5. rank the moments by score and return the best top_k.
"""
from vsearch.common.contracts import Moment, QueryPlan
from vsearch.common.db import connect
from vsearch.common.log import log
from vsearch.models import embedder
from vsearch.search import planner, retrieve, settings
from vsearch.search.fusion import fuse
from vsearch.search.grouping import group_hits
from vsearch.search.rerank import rerank


def event_hits(conn, description: str, weights: dict[str, float], filename: str | None = None) -> list[tuple]:
    """Scored hits (video_id, filename, t, score) for ONE event, visual and speech fused.
    `filename` limits retrieval to one video."""
    visual = retrieve.visual_candidates(conn, embedder.embed_text(description), filename)
    speech = retrieve.transcripts(conn, description, filename=filename)
    # Weights are only meaningful when both signals exist: with no speech match, plain CLIP similarity is used.
    if not speech:
        return retrieve.keep_near_best(visual, settings.SCORE_MARGIN)
    scores = [h[3] for h in visual]
    if len(scores) > 1 and max(scores) - min(scores) < settings.FLAT_VISUAL_SPREAD:
        visual = []          # picture can't tell the frames apart: let the speech spans set the moment
    else:
        visual = retrieve.keep_near_best(visual, settings.SCORE_MARGIN)
    return fuse(visual, speech, weights["visual"], weights["speech"], settings.FRAME_LEN_SEC)


def search_with_plan(query: str, plan: QueryPlan, top_k: int = 5, *, only_video: str | None = None) -> list[Moment]:
    """Run a given plan. Used by search(); also lets experiments force a plan (e.g. frame-only vs ordered)
    and, with `only_video` (a file name), ask "where in THIS video?" instead of searching the whole collection."""
    with connect() as conn:
        per_event = {e.id: event_hits(conn, e.description, e.weights, only_video) for e in plan.events}

    if not plan.relations:                       # one event (or unrelated events: only the first is searched)
        hits = per_event[plan.events[0].id]
        if not hits:
            return []
        return group_hits(hits, settings.MERGE_GAP_SEC, settings.FRAME_LEN_SEC)[:top_k]

    n = settings.RERANK_CANDIDATES_PER_EVENT
    candidates = {eid: sorted(h, key=lambda x: -x[3])[:n] for eid, h in per_event.items()}
    return rerank(plan, candidates, top_n=top_k)


def search(query: str, top_k: int = 5) -> list[Moment]:
    plan = planner.plan_query(query)
    moments = search_with_plan(query, plan, top_k)
    if not moments and plan.relations:
        # Nothing satisfied the order. Better to show the best single-event matches than nothing at all.
        log(f"no ordered match for {query!r}; falling back to a single-event search")
        moments = search_with_plan(query, planner.default_plan(query), top_k)
    return moments
