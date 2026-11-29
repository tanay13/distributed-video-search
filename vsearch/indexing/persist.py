"""Contract: save_segment(conn, task, result). Upserts only, and must NOT commit: the worker commits it in
the same transaction that marks the segment DONE, so a segment can never be DONE without its rows."""
from vsearch.common.contracts import SegmentResult, SegmentTask

UPSERT_FRAME_SQL = """
INSERT INTO frames (video_id, segment_id, timestamp_sec, embedding, config_version)
VALUES (%s, %s, %s, %s, %s)
ON CONFLICT (video_id, segment_id, timestamp_sec)
DO UPDATE SET embedding = EXCLUDED.embedding,    -- re-processing overwrites instead of duplicating
              config_version = EXCLUDED.config_version
"""


# transcripts has no natural key (whisper may split speech differently between runs), so a segment's
# pieces are replaced as a whole: delete then insert, in the worker's transaction.
DELETE_TRANSCRIPTS_SQL = "DELETE FROM transcripts WHERE video_id = %s AND segment_id = %s"
INSERT_TRANSCRIPT_SQL = """
INSERT INTO transcripts (video_id, segment_id, start_sec, end_sec, text, config_version)
VALUES (%s, %s, %s, %s, %s, %s)
"""


# Scene cuts this segment owns (A4); replaced as a whole like transcripts. finalize_video merges them.
DELETE_CUTS_SQL = "DELETE FROM scene_cuts WHERE video_id = %s AND segment_id = %s"
INSERT_CUT_SQL = "INSERT INTO scene_cuts (video_id, segment_id, cut_sec) VALUES (%s, %s, %s)"


def save_segment(conn, task: SegmentTask, result: SegmentResult) -> None:
    # The config the rows were actually made with (process_segment puts it in stats); the task's as fallback.
    config = result.stats.get("config_version") or task.config_version or None
    with conn.cursor() as cur:
        cur.executemany(UPSERT_FRAME_SQL, [
            (f.video_id, f.segment_id, f.timestamp_sec, f.embedding, config) for f in result.frames])
        cur.execute(DELETE_TRANSCRIPTS_SQL, (task.video_id, task.segment_id))
        if result.transcripts:
            cur.executemany(INSERT_TRANSCRIPT_SQL, [
                (t.video_id, t.segment_id, t.start_sec, t.end_sec, t.text, config) for t in result.transcripts])
        cur.execute(DELETE_CUTS_SQL, (task.video_id, task.segment_id))
        if result.scene_cuts:
            cur.executemany(INSERT_CUT_SQL, [(task.video_id, task.segment_id, c) for c in result.scene_cuts])
