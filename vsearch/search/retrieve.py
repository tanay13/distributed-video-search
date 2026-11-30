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
WHERE (%(fn)s::text IS NULL OR v.filename = %(fn)s)  -- optional: only this video (evaluation uses it)
ORDER BY f.embedding <=> %(q)s                       -- smallest cosine distance first
LIMIT %(n)s
"""


def frames(conn, query_vec, n: int | None = None, filename: str | None = None) -> list[tuple]:
    """The n frames closest to query_vec (a normalized CLIP text vector), best first.
    `filename` limits the search to one video (default: all videos)."""
    n = settings.CANDIDATE_FRAMES if n is None else n
    return conn.execute(FRAMES_SQL, {"q": query_vec, "n": n, "fn": filename}).fetchall()


# Coarse-to-fine: first find the scenes whose average picture is closest to the query (few rows, so it is cheap),
# then compare the query with only the frames inside those scenes. Same output shape as frames().
SCENE_FRAMES_SQL = """
WITH top_scenes AS (
    SELECT s.video_id, s.scene_id
    FROM scenes s
    JOIN videos sv ON sv.video_id = s.video_id
    WHERE (%(fn)s::text IS NULL OR sv.filename = %(fn)s)
    ORDER BY s.embedding <=> %(q)s
    LIMIT %(scenes)s
)
SELECT v.video_id, v.filename, f.timestamp_sec,
       1 - (f.embedding <=> %(q)s) AS score
FROM top_scenes t
JOIN frames f ON f.video_id = t.video_id AND f.scene_id = t.scene_id
JOIN videos v ON v.video_id = f.video_id
ORDER BY f.embedding <=> %(q)s
LIMIT %(n)s
"""


def frames_in_top_scenes(conn, query_vec, n: int | None = None, scenes: int | None = None,
                         filename: str | None = None) -> list[tuple]:
    """The n best frames among the `scenes` best scenes, best first. Empty if no scenes are indexed
    (SCENES=false, or the video is not finalized yet): the caller then falls back to frames()."""
    n = settings.CANDIDATE_FRAMES if n is None else n
    scenes = settings.CANDIDATE_SCENES if scenes is None else scenes
    return conn.execute(SCENE_FRAMES_SQL, {"q": query_vec, "n": n, "scenes": scenes, "fn": filename}).fetchall()


def visual_candidates(conn, query_vec, filename: str | None = None) -> list[tuple]:
    """Frame candidates for one event: coarse-to-fine when enabled and scenes exist, else every frame."""
    if settings.COARSE_TO_FINE:
        hits = frames_in_top_scenes(conn, query_vec, filename=filename)
        if hits:
            return hits
    return frames(conn, query_vec, filename=filename)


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
  AND (%(fn)s::text IS NULL OR v.filename = %(fn)s)
ORDER BY rank DESC
LIMIT %(n)s
"""


# Same query over speech WINDOWS (about 20 s of speech, migration 302) instead of single transcript pieces.
# A window that contains several of the query's words close together outranks one that has a single word, and
# the answer is a few sentences long rather than one.
WINDOWS_SQL = """
SELECT v.video_id, v.filename, w.start_sec, w.end_sec,
       ts_rank_cd(w.search_vector, q) AS rank
FROM speech_windows w
JOIN videos v ON v.video_id = w.video_id,
     (SELECT replace(plainto_tsquery('english', %(text)s)::text, '&', '|')::tsquery) AS tq(q)
WHERE w.search_vector @@ q
  AND (%(fn)s::text IS NULL OR v.filename = %(fn)s)
ORDER BY rank DESC
LIMIT %(n)s
"""


def transcripts(conn, text: str, n: int | None = None, filename: str | None = None) -> list[tuple]:
    """Speech matching ANY content word in `text`, best first.

    Returns (video_id, filename, start_sec, end_sec, rank). With SPEECH_WINDOWS on (default) the rows are ~20 s
    windows; if none match (or windows are not built yet) it falls back to single transcript pieces.
    Rank is Postgres' ts_rank_cd, so it is only comparable within one query (fusion normalizes it).
    A query with no usable words returns [].
    """
    n = settings.CANDIDATE_TRANSCRIPTS if n is None else n
    params = {"text": text, "n": n, "fn": filename}
    if settings.SPEECH_WINDOWS:
        rows = conn.execute(WINDOWS_SQL, params).fetchall()
        if rows:
            return rows
    return conn.execute(TRANSCRIPTS_SQL, params).fetchall()
