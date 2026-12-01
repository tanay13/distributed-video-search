"""The worker loop. Claims segments one at a time and, for each one:
indexing.process_segment (frames -> CLIP, Whisper, scene cuts) -> ONE transaction: indexing.save_segment + DONE
(+ READY + hooks).

Run:  uv run python -m vsearch.pipeline.worker      # process until nothing is left to do
      KEEP_FRAMES=1 uv run python -m vsearch.pipeline.worker   # also save frames to ./debug_frames/

Run it in 2 terminals at once and both will share the work without taking the same segment.

Crash recovery (T1): a worker killed mid-segment leaves it PROCESSING. Once LEASE_SEC has passed, another worker
claims it again (see queue/postgres.py). A failed segment is retried until MAX_ATTEMPTS. Every write is fenced:
before saving, a worker checks the segment is still its own (same worker_id AND same attempt), so a worker that
was only slow, not dead, can't overwrite the new owner's work.
"""
import signal
import time

from vsearch.common.contracts import SegmentResult, SegmentTask
from vsearch.common.db import connect
from vsearch.common.log import WORKER_ID, log
from vsearch.indexing.persist import save_segment
from vsearch.indexing.process import process_segment
from vsearch.models import embedder
from vsearch.pipeline import settings
from vsearch.pipeline.hooks import on_video_ready
from vsearch.pipeline.queue import messages as rabbit_messages
from vsearch.pipeline.queue import postgres as queue
from vsearch.pipeline.queue import rabbitmq


class LostLease(Exception):
    """The segment was claimed again by another worker (our lease expired). Our result must be thrown away."""


# Lock the segment row and check it is still ours. `attempt` is the fencing token: it went up if anyone re-claimed.
OWN_SQL = """
SELECT 1 FROM segments
WHERE video_id = %s AND segment_id = %s AND status = 'PROCESSING' AND worker_id = %s AND attempt = %s
FOR UPDATE
"""


def _own(conn, task: SegmentTask, worker_id: str) -> bool:
    return conn.execute(OWN_SQL, (task.video_id, task.segment_id, worker_id, task.attempt)).fetchone() is not None


def finish_segment(conn, task: SegmentTask, result: SegmentResult, worker_id: str = WORKER_ID) -> bool:
    """ONE transaction: check we still own the segment + save indexing rows + mark DONE + maybe mark the video
    READY (+ hooks). Either all of it is saved or none of it, so a segment can never be DONE without its rows.
    Returns True if this was the video's last segment. Raises LostLease (after rolling back) if it isn't ours."""
    if not _own(conn, task, worker_id):          # locks the row: nobody can re-claim it until we commit
        conn.rollback()
        raise LostLease(f"segment was re-claimed (our attempt {task.attempt})")
    save_segment(conn, task, result)
    conn.execute(
        "UPDATE segments SET status = 'DONE', updated_at = now() WHERE video_id = %s AND segment_id = %s",
        (task.video_id, task.segment_id))
    # Lock the video row so two workers finishing the last two segments at the same moment take
    # turns on the "am I the last one?" check below.
    conn.execute("SELECT 1 FROM videos WHERE video_id = %s FOR UPDATE", (task.video_id,))
    became_ready = conn.execute(
        """UPDATE videos SET status = 'READY'
           WHERE video_id = %s AND status <> 'READY' AND NOT EXISTS (
               SELECT 1 FROM segments WHERE video_id = %s AND status <> 'DONE')
           RETURNING video_id""",
        (task.video_id, task.video_id)).fetchone() is not None
    if became_ready:
        on_video_ready(conn, task.video_id)
    conn.commit()
    return became_ready


def mark_failed(conn, task: SegmentTask, worker_id: str = WORKER_ID) -> str:
    """Mark our segment FAILED. Returns 'retry' (another attempt is allowed), 'gave up' (it was the last attempt:
    the video is FAILED too) or 'not ours' (it was re-claimed meanwhile; leave it alone)."""
    conn.rollback()  # discard anything half-written for this segment
    row = conn.execute(
        """UPDATE segments SET status = 'FAILED', updated_at = now()
           WHERE video_id = %s AND segment_id = %s AND status = 'PROCESSING' AND worker_id = %s AND attempt = %s
           RETURNING attempt""",
        (task.video_id, task.segment_id, worker_id, task.attempt)).fetchone()
    outcome = "not ours" if row is None else ("retry" if row[0] < settings.MAX_ATTEMPTS else "gave up")
    if outcome == "gave up":
        conn.execute("UPDATE videos SET status = 'FAILED' WHERE video_id = %s", (task.video_id,))
    conn.commit()
    return outcome


_stopping = False


def _request_stop(signum, frame) -> None:
    """SIGTERM / SIGINT (docker stop, a k8s pod shutting down, Ctrl-C): finish the current segment, then exit.
    As PID 1 in a container the process gets no default SIGTERM handler, so without this `docker stop` would wait
    and then SIGKILL. If the segment takes longer than the grace period, the SIGKILL is still safe (lease, T1)."""
    global _stopping
    if _stopping:                       # second signal: stop right away
        raise KeyboardInterrupt
    _stopping = True
    log("stop requested: finishing the current segment, then exiting")


def handle(conn, task: SegmentTask) -> str:
    """Index one claimed segment and save it. Returns what happened, which the RabbitMQ loop turns into ack / nack:
      'done'      saved, segment DONE                                   -> ack
      'lost'      re-claimed by another worker meanwhile, result dropped -> ack (the new owner has its own message)
      'retry'     failed, another attempt is allowed                    -> nack + requeue
      'gave up'   failed on the last attempt, segment + video FAILED     -> nack, no requeue (dead-letter queue)
      'not ours'  failed, but it had been re-claimed meanwhile           -> ack
    """
    log(f"claimed segment {task.start_sec:.1f}s-{task.end_sec:.1f}s (attempt {task.attempt})",
        task.video_id, task.segment_id)
    try:
        result = process_segment(task)
        log(f"indexed {result.stats}", task.video_id, task.segment_id)
        ready = finish_segment(conn, task, result)
        log(f"DONE, saved {len(result.frames)} frame embeddings"
            + (" | video READY" if ready else ""), task.video_id, task.segment_id)
        return "done"
    except LostLease as e:
        log(f"DROPPED: {e}", task.video_id, task.segment_id)
        return "lost"
    except Exception as e:
        outcome = mark_failed(conn, task)
        log(f"FAILED ({outcome}, attempt {task.attempt}/{settings.MAX_ATTEMPTS}): {e!r}",
            task.video_id, task.segment_id)
        return outcome


def _nap(seconds: float) -> None:
    for _ in range(int(seconds * 10)):     # short naps, so a stop request is seen quickly
        if _stopping:
            return
        time.sleep(0.1)


def _run_postgres(conn, video_id: str | None) -> None:
    """The segments table is the queue: claim the oldest claimable segment (T1 rules), handle it, repeat."""
    while not _stopping:
        task = queue.claim(conn, WORKER_ID, video_id)
        if task is None:
            # Nothing claimable now. If others still hold segments, one of them may crash and its segment
            # becomes claimable when the lease runs out, so keep checking. Otherwise all work is finished.
            if settings.EXIT_WHEN_IDLE and queue.in_flight(conn, video_id) == 0:
                return
            _nap(settings.POLL_SEC)
            continue
        handle(conn, task)


ACK = {"done": "ack", "lost": "ack", "not ours": "ack", "skip": "ack", "retry": "requeue", "gave up": "dead-letter"}


def _deliver(conn, body: bytes) -> str:
    """One RabbitMQ message: claim its segment in Postgres, then handle it. Returns a key of ACK."""
    msg = rabbit_messages.decode(body)
    claimed = queue.claim_segment(conn, WORKER_ID, msg.video_id, msg.segment_id)
    if isinstance(claimed, str):           # 'done' (duplicate message), 'missing' (video deleted), 'gave up'
        log(f"message skipped: segment is {claimed}", msg.video_id, msg.segment_id)
        return "gave up" if claimed == "gave up" else "skip"
    return handle(conn, claimed)


def _run_rabbitmq(conn, video_id: str | None) -> None:
    """Consume segment_tasks with prefetch 1. The ack goes out only after the segment's transaction committed.

    pika's BlockingConnection must keep answering RabbitMQ's heartbeats, or RabbitMQ closes the connection and gives
    the message to another worker while we are still indexing. So the work runs in a helper thread and this thread
    keeps the connection alive (process_data_events) until it finishes. Only this thread touches the channel."""
    from concurrent.futures import ThreadPoolExecutor

    connection = rabbitmq.connect()
    channel = connection.channel()
    rabbitmq.declare(channel)
    channel.basic_qos(prefetch_count=settings.PREFETCH)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        for method, _props, body in channel.consume(settings.QUEUE_NAME, inactivity_timeout=1):
            if method is None:             # no message for 1 s
                if _stopping:
                    break
                waiting = channel.queue_declare(settings.QUEUE_NAME, passive=True).method.message_count
                if settings.EXIT_WHEN_IDLE and waiting == 0 and queue.in_flight(conn) == 0:
                    break
                continue
            job = pool.submit(_deliver, conn, body)
            while not job.done():
                connection.process_data_events(time_limit=1)
            try:
                action = ACK[job.result()]
            except Exception as e:         # DB unreachable etc.: let another worker try
                log(f"could not handle message: {e!r}")
                action = "requeue"
            if action == "ack":
                channel.basic_ack(method.delivery_tag)
            else:
                channel.basic_nack(method.delivery_tag, requeue=(action == "requeue"))
            if _stopping:
                break
    finally:
        try:
            channel.cancel()               # unacked messages (none, normally) go back to the queue
            connection.close()
        except Exception:
            pass
        pool.shutdown()


def run(video_id: str | None = None) -> None:
    global _stopping
    _stopping = False
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    log(f"started (queue: {settings.QUEUE_BACKEND})")
    embedder.load()  # load CLIP once, before taking any work
    with connect() as conn:
        if settings.QUEUE_BACKEND == "rabbitmq":
            if video_id:
                raise ValueError("video_id filtering only works with QUEUE_BACKEND=postgres")
            _run_rabbitmq(conn, video_id)
        else:
            _run_postgres(conn, video_id)
    log("nothing left to do, exiting" if not _stopping else "stopped")


if __name__ == "__main__":
    run()
