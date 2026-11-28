"""Candidate retrieval: ask the database for frames that might match the query.

Each function returns plain tuples (video_id, filename, timestamp_sec, score) so that grouping and
(later) fusion/reranking stay pure functions that tests can feed by hand.
"""
from vsearch.search import settings

FRAMES_SQL = """
SELECT v.video_id, v.filename, f.timestamp_sec,
       1 - (f.embedding <=> %(q)s) AS score          -- cosine similarity (1 = identical direction)
FROM frames f
JOIN videos v ON v.video_id = f.video_id
ORDER BY f.embedding <=> %(q)s                       -- smallest cosine distance first
LIMIT %(n)s
"""


def frames(conn, query_vec, n: int | None = None) -> list[tuple]:
    """The n frames closest to query_vec (a normalized CLIP text vector), best first."""
    n = settings.CANDIDATE_FRAMES if n is None else n
    return conn.execute(FRAMES_SQL, {"q": query_vec, "n": n}).fetchall()


def keep_near_best(hits: list[tuple], margin: float) -> list[tuple]:
    """Drop weak hits. CLIP scores are relative, so "weak" means "much worse than the best match",
    not "below some fixed number". Without this, weak frames next to a real match stretch the range.
    """
    if not hits:
        return []
    best = max(h[3] for h in hits)
    return [h for h in hits if h[3] >= best - margin]


# A natural-language question ("where does he say deadlock") has words the speaker never said ("say"), so
# requiring every word (websearch_to_tsquery's AND) finds nothing. Match ANY content word instead:
# plainto_tsquery drops stop-words and stems, we turn its ANDs into ORs, and ts_rank_cd then ranks pieces
# that contain more of the words (close together) higher.
TRANSCRIPTS_SQL = """
SELECT v.video_id, v.filename, t.start_sec, t.end_sec,
       ts_rank_cd(t.search_vector, q) AS rank
FROM transcripts t
JOIN videos v ON v.video_id = t.video_id,
     (SELECT replace(plainto_tsquery('english', %(text)s)::text, '&', '|')::tsquery) AS tq(q)
WHERE t.search_vector @@ q
ORDER BY rank DESC
LIMIT %(n)s
"""


def transcripts(conn, text: str, n: int | None = None) -> list[tuple]:
    """Transcript pieces matching ANY content word in `text`, best first.

    Returns (video_id, filename, start_sec, end_sec, rank). Rank is Postgres' ts_rank_cd, so it is only
    comparable within one query (fusion normalizes it). A query with no usable words returns [].
    """
    n = settings.CANDIDATE_TRANSCRIPTS if n is None else n
    return conn.execute(TRANSCRIPTS_SQL, {"text": text, "n": n}).fetchall()
