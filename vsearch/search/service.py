"""Contract: search(query, top_k=5) -> list[Moment]. Read-only.

How it works:
  1. embed the query text with CLIP (same model as the frames -> same vector space)
  2. ask pgvector for the N frames whose vectors are closest to the query vector,
     and keep only those scoring close to the best one
  3. look for transcript pieces matching the words; if there are any, fuse them with the frame scores
  4. group hits that are close in time (same video) into one moment: start -> end
  5. rank the moments by their best score
"""
from vsearch.common.contracts import Moment
from vsearch.common.db import connect
from vsearch.models import embedder
from vsearch.search import retrieve, settings
from vsearch.search.fusion import fuse
from vsearch.search.grouping import group_hits


def search(query: str, top_k: int = 5) -> list[Moment]:
    q = embedder.embed_text(query)
    with connect() as conn:
        hits = retrieve.frames(conn, q)
        speech = retrieve.transcripts(conn, query)
    hits = retrieve.keep_near_best(hits, settings.SCORE_MARGIN)
    if speech:       # no transcripts (e.g. no audio indexed yet): behave exactly like visual-only search
        hits = fuse(hits, speech, settings.W_VISUAL, settings.W_SPEECH, settings.FRAME_LEN_SEC)
    if not hits:
        return []
    return group_hits(hits, settings.MERGE_GAP_SEC, settings.FRAME_LEN_SEC)[:top_k]
