"""Combine visual (CLIP) and speech (full-text) evidence into one list of hits. Pure functions, no DB.

Score of a moment = w_visual * clip_similarity + w_speech * normalized_text_rank   (README §5.7)
where normalized_text_rank = ts_rank / best ts_rank of this query, so it lies in [0, 1].

Output hits use the same tuple shape as retrieve.frames: (video_id, filename, timestamp_sec, score),
so they can go straight into grouping.group_hits or rerank.rerank.
"""


def fuse(visual: list[tuple], speech: list[tuple], w_visual: float, w_speech: float,
         frame_len: float) -> list[tuple]:
    """visual: [(video_id, filename, t, clip_sim)], speech: [(video_id, filename, start, end, rank)]."""
    best_rank = max((s[4] for s in speech), default=0.0)
    if best_rank <= 0:
        return [(v, f, t, w_visual * score) for v, f, t, score in visual]

    # Speech strength at each visual hit: the best piece whose time span contains that frame.
    out = []
    for v, f, t, clip in visual:
        text = max((s[4] for s in speech if str(s[0]) == str(v) and s[2] <= t < s[3]), default=0.0)
        out.append((v, f, t, w_visual * clip + w_speech * text / best_rank))

    # Speech pieces no visual hit falls inside still count, as one hit per frame_len of speech.
    # The speech part alone is scored (the visual part is 0), so spoken moments can be found
    # even when CLIP finds nothing.
    for v, f, start, end, rank in speech:
        if any(str(h[0]) == str(v) and start <= h[2] < end for h in visual):
            continue
        t = start
        while t < end:
            out.append((v, f, t, w_speech * rank / best_rank))
            t += frame_len
    return out
