"""Queue backend #1: the `segments` table itself is the queue (FOR UPDATE SKIP LOCKED).
RabbitMQ (T2) will be a second backend with the same claim() shape.

A segment can be claimed when it is
  - PENDING                                              never tried
  - PROCESSING for longer than LEASE_SEC                 its worker crashed (T1)
  - FAILED with attempt < MAX_ATTEMPTS                   retry (T1)
DONE segments are never claimed again. Every claim adds 1 to `attempt`, so `attempt` is also a fencing token:
a worker whose lease expired sees a higher attempt on its row and knows the segment is no longer its own.
"""
from vsearch.common.contracts import SegmentTask
from vsearch.pipeline import settings

# Segments abandoned on their last allowed attempt: nobody may retry them, so they are FAILED for good.
REAP_SQL = """
WITH dead AS (
    UPDATE segments SET status = 'FAILED', updated_at = now()
    WHERE status = 'PROCESSING'
      AND updated_at < now() - make_interval(secs => %(lease)s)
      AND attempt >= %(max)s
      AND (%(video)s::uuid IS NULL OR video_id = %(video)s::uuid)
    RETURNING video_id
)
UPDATE videos SET status = 'FAILED' WHERE video_id IN (SELECT video_id FROM dead)
RETURNING video_id
"""

CLAIM_SQL = """
UPDATE segments s
SET status = 'PROCESSING', attempt = s.attempt + 1, worker_id = %(worker)s, updated_at = now()
FROM videos v
WHERE v.video_id = s.video_id
  AND (s.video_id, s.segment_id) = (
        SELECT video_id, segment_id FROM segments
        WHERE (status = 'PENDING'
               OR (status = 'PROCESSING' AND updated_at < now() - make_interval(secs => %(lease)s)
                   AND attempt < %(max)s)
               OR (status = 'FAILED' AND attempt < %(max)s))
          AND (%(video)s::uuid IS NULL OR video_id = %(video)s::uuid)
        ORDER BY updated_at, segment_id    -- oldest first: a just-failed segment goes to the back of the line
        LIMIT 1
        FOR UPDATE SKIP LOCKED             -- skip rows another worker is claiming right now
  )
RETURNING s.video_id, s.segment_id, s.start_sec, s.end_sec, v.object_key, s.attempt,
          COALESCE(v.config_version, '')
"""

# Is any segment still being worked on (lease not expired yet)? Then there may be work later, if that worker dies.
IN_FLIGHT_SQL = """
SELECT count(*) FROM segments
WHERE status = 'PROCESSING' AND (%(video)s::uuid IS NULL OR video_id = %(video)s::uuid)
"""


def _params(worker_id: str = "", video_id: str | None = None) -> dict:
    return {"worker": worker_id, "lease": settings.LEASE_SEC, "max": settings.MAX_ATTEMPTS, "video": video_id}


def claim(conn, worker_id: str, video_id: str | None = None) -> SegmentTask | None:
    """Atomically take one claimable segment and mark it PROCESSING. Returns None if nothing is claimable now.
    `video_id` limits the claim to one video (tests and experiments use it)."""
    for (vid,) in conn.execute(REAP_SQL, _params(video_id=video_id)).fetchall():
        print(f"[queue] video {str(vid)[:8]} FAILED: a segment was abandoned on its last attempt", flush=True)
    row = conn.execute(CLAIM_SQL, _params(worker_id, video_id)).fetchone()
    conn.commit()  # commit right away so other workers see it as PROCESSING
    if row is None:
        return None
    video_id, segment_id, start, end, object_key, attempt, config_version = row
    return SegmentTask(str(video_id), segment_id, start, end, object_key, attempt, config_version)


def in_flight(conn, video_id: str | None = None) -> int:
    """How many segments other workers are processing right now."""
    n = conn.execute(IN_FLIGHT_SQL, _params(video_id=video_id)).fetchone()[0]
    conn.commit()
    return n
