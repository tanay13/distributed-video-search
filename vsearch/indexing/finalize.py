"""Contract: finalize_video(conn, video_id). Called once, when all segments of a video are DONE, inside the
transaction that flips the video to READY. No commit. Must be idempotent.

A4: merge the per-segment scene cuts into the video's scenes:
  1. read every segment's cuts (scene_cuts) -> merge_cuts -> scene intervals over [0, duration]
  2. frames.scene_id = which interval the frame's timestamp falls in
  3. scenes = one row per interval that has frames, embedding = normalized mean of its frame embeddings
Rebuilt from scratch each time (delete + insert), so running it twice gives the same rows.
"""
from vsearch.indexing import settings
from vsearch.indexing.scenes import merge_cuts, scene_intervals

SET_SCENE_IDS_SQL = """
UPDATE frames f SET scene_id = (SELECT count(*) FROM unnest(%(cuts)s::float8[]) AS c(t) WHERE c.t <= f.timestamp_sec)
WHERE f.video_id = %(video_id)s
"""

INSERT_SCENES_SQL = """
INSERT INTO scenes (video_id, scene_id, start_sec, end_sec, frame_count, embedding, config_version)
SELECT %(video_id)s, s.scene_id, s.start_sec, s.end_sec, count(*), l2_normalize(avg(f.embedding)), %(config)s
FROM unnest(%(ids)s::int[], %(starts)s::float8[], %(ends)s::float8[]) AS s(scene_id, start_sec, end_sec)
JOIN frames f ON f.video_id = %(video_id)s AND f.scene_id = s.scene_id
GROUP BY s.scene_id, s.start_sec, s.end_sec
"""


def finalize_video(conn, video_id: str) -> None:
    row = conn.execute("SELECT duration_sec, config_version FROM videos WHERE video_id = %s", (video_id,)).fetchone()
    if row is None:
        return
    duration, config = row
    if duration is None:   # ingest always sets it; fall back to the last indexed moment
        duration = conn.execute("SELECT max(end_sec) FROM segments WHERE video_id = %s", (video_id,)).fetchone()[0]

    raw = [r[0] for r in conn.execute("SELECT cut_sec FROM scene_cuts WHERE video_id = %s", (video_id,))]
    cuts = merge_cuts(raw, duration, settings.MIN_SCENE_SEC)
    scenes = scene_intervals(cuts, duration)

    conn.execute(SET_SCENE_IDS_SQL, {"cuts": cuts, "video_id": video_id})
    conn.execute("DELETE FROM scenes WHERE video_id = %s", (video_id,))
    conn.execute(INSERT_SCENES_SQL, {
        "video_id": video_id, "config": config,
        "ids": [k for k, _, _ in scenes], "starts": [s for _, s, _ in scenes], "ends": [e for _, _, e in scenes]})
