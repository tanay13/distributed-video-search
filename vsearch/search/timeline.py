"""Contract: build_timeline(conn, video_id). Called once per video inside the transaction that flips it to
READY. No commit. Must be idempotent (delete + insert for that video).

Builds, for one video,
  - the `timeline` table (migration 301): one row per
      visual interval: a run of sampled frames with no gap bigger than TIMELINE_VISUAL_GAP_SEC
      speech interval: a transcript piece; pieces cut by a segment boundary are joined into one
  - the `speech_windows` table (migration 302): overlapping windows of speech (about 20 s, a new one every 10 s),
    so search can rank several sentences together and answer with a human-sized span.
All times are global video seconds. The merging rules are pure functions so tests need no database.
"""
from vsearch.search import settings


def merge_visual(timestamps: list[float], max_gap: float, frame_len: float) -> list[tuple[float, float]]:
    """Sorted frame timestamps -> [(start, end)]. A frame sampled at t stands for t .. t + frame_len."""
    out: list[list[float]] = []
    for t in sorted(set(timestamps)):
        if out and t - out[-1][1] <= max_gap:
            out[-1][1] = max(out[-1][1], t + frame_len)
        else:
            out.append([t, t + frame_len])
    return [(s, e) for s, e in out]


def merge_speech(pieces: list[tuple], join_sec: float) -> list[tuple[float, float, str]]:
    """pieces: [(segment_id, start_sec, end_sec, text)] -> [(start, end, text)].

    - Exact duplicates (same span and text, e.g. from overlapping segments) collapse to one.
    - A piece that starts within join_sec of the previous piece's end AND comes from a different
      segment continues it (a sentence cut by a segment boundary): they become one interval.
    - Pieces from the same segment are never joined; they are separate sentences.
    """
    ordered = sorted({(s, e, t.strip(), seg) for seg, s, e, t in pieces if t.strip()})
    out: list[list] = []          # [start, end, text, segment_id of the last piece]
    seen = set()
    for start, end, text, seg in ordered:
        if (start, end, text) in seen:
            continue
        seen.add((start, end, text))
        if out and seg != out[-1][3] and start - out[-1][1] <= join_sec:
            out[-1][1] = max(out[-1][1], end)
            out[-1][2] += " " + text
            out[-1][3] = seg
        else:
            out.append([start, end, text, seg])
    return [(s, e, t) for s, e, t, _ in out]


def make_windows(intervals: list[tuple[float, float, str]], window_sec: float,
                 stride_sec: float) -> list[tuple[float, float, str]]:
    """Speech intervals [(start, end, text)] -> overlapping windows [(start, end, text)].

    Window k covers [k*stride, k*stride + window). It holds every interval whose midpoint falls inside, so each
    sentence lands in window_sec / stride_sec windows. A window's bounds are those of its first and last sentence
    (not the nominal window), and its text is the sentences joined. Empty windows and exact duplicates
    (sparse speech: neighbouring windows holding the same sentences) are dropped.
    """
    if not intervals:
        return []
    mids = [((s + e) / 2, s, e, t) for s, e, t in sorted(intervals)]
    first, last = int(mids[0][0] // stride_sec), int(mids[-1][0] // stride_sec)
    out, seen = [], set()
    for k in range(first, last + 1):
        lo, hi = k * stride_sec, k * stride_sec + window_sec
        inside = [m for m in mids if lo <= m[0] < hi]
        if not inside:
            continue
        window = (min(m[1] for m in inside), max(m[2] for m in inside), " ".join(m[3] for m in inside))
        if window not in seen:
            seen.add(window)
            out.append(window)
    return sorted(out)


def build_timeline(conn, video_id: str) -> None:
    frame_ts = [r[0] for r in conn.execute(
        "SELECT timestamp_sec FROM frames WHERE video_id = %s", (video_id,)).fetchall()]
    pieces = conn.execute(
        "SELECT segment_id, start_sec, end_sec, text FROM transcripts WHERE video_id = %s", (video_id,)
    ).fetchall()

    speech = merge_speech(pieces, settings.TIMELINE_JOIN_SEC)
    rows = [(video_id, s, e, "visual", None)
            for s, e in merge_visual(frame_ts, settings.TIMELINE_VISUAL_GAP_SEC, settings.FRAME_LEN_SEC)]
    rows += [(video_id, s, e, "speech", t) for s, e, t in speech]
    windows = make_windows(speech, settings.SPEECH_WINDOW_SEC, settings.SPEECH_WINDOW_STRIDE_SEC)

    conn.execute("DELETE FROM timeline WHERE video_id = %s", (video_id,))     # idempotent: rebuild from scratch
    for row in sorted(rows, key=lambda r: (r[1], r[3])):
        conn.execute("INSERT INTO timeline (video_id, start_sec, end_sec, kind, text) "
                     "VALUES (%s, %s, %s, %s, %s)", row)
    conn.execute("DELETE FROM speech_windows WHERE video_id = %s", (video_id,))
    for s, e, t in windows:
        conn.execute("INSERT INTO speech_windows (video_id, start_sec, end_sec, text) VALUES (%s, %s, %s, %s)",
                     (video_id, s, e, t))
