"""Contract: save_segment(conn, task, result). Upserts only, and must NOT commit: the worker commits it in
the same transaction that marks the segment DONE, so a segment can never be DONE without its rows."""
from vsearch.common.contracts import SegmentResult, SegmentTask

UPSERT_FRAME_SQL = """
INSERT INTO frames (video_id, segment_id, timestamp_sec, embedding)
VALUES (%s, %s, %s, %s)
ON CONFLICT (video_id, segment_id, timestamp_sec)
DO UPDATE SET embedding = EXCLUDED.embedding     -- re-processing overwrites instead of duplicating
"""


# transcripts has no natural key (whisper may split speech differently between runs), so a segment's
# pieces are replaced as a whole: delete then insert, in the worker's transaction.
DELETE_TRANSCRIPTS_SQL = "DELETE FROM transcripts WHERE video_id = %s AND segment_id = %s"
INSERT_TRANSCRIPT_SQL = """
INSERT INTO transcripts (video_id, segment_id, start_sec, end_sec, text) VALUES (%s, %s, %s, %s, %s)
"""


def save_segment(conn, task: SegmentTask, result: SegmentResult) -> None:
    with conn.cursor() as cur:
        cur.executemany(UPSERT_FRAME_SQL, [
            (f.video_id, f.segment_id, f.timestamp_sec, f.embedding) for f in result.frames])
        cur.execute(DELETE_TRANSCRIPTS_SQL, (task.video_id, task.segment_id))
        if result.transcripts:
            cur.executemany(INSERT_TRANSCRIPT_SQL, [
                (t.video_id, t.segment_id, t.start_sec, t.end_sec, t.text) for t in result.transcripts])
