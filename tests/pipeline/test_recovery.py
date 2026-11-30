"""T1: crash recovery and retries.

Unit tests (always run) check the worker's decisions with a fake connection. The DB tests (RUN_DB_TESTS=1, needs
the docker Postgres) run the real claim / lease / retry SQL on a throwaway video that is deleted afterwards.
"""
import os
import uuid

import pytest

from vsearch.common.contracts import SegmentResult, SegmentTask
from vsearch.pipeline import settings, worker
from vsearch.pipeline.queue import postgres as queue

TASK = SegmentTask("00000000-0000-0000-0000-000000000001", 0, 0.0, 30.0, "raw/x.mp4", 2, "cfg")
EMPTY = SegmentResult(frames=[], transcripts=[], stats={})


class FakeConn:
    """Answers fetchone() from a queue of canned rows and records every SQL statement."""

    def __init__(self, rows):
        self.rows, self.sql, self.commits, self.rollbacks = list(rows), [], 0, 0

    def execute(self, sql, params=None):
        self.sql.append(" ".join(sql.split()))
        return self

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


# ------------------------------------------------------------------ unit tests (no database)

def test_finish_refuses_a_segment_that_was_reclaimed():
    conn = FakeConn([None])                      # ownership check finds no row: someone else has it now
    with pytest.raises(worker.LostLease):
        worker.finish_segment(conn, TASK, EMPTY, worker_id="w1")
    assert conn.rollbacks == 1 and conn.commits == 0
    assert len(conn.sql) == 1                    # nothing was written after the failed check


def test_failed_segment_is_retried_before_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "MAX_ATTEMPTS", 3)
    conn = FakeConn([(2,)])                      # attempt 2 of 3
    assert worker.mark_failed(conn, TASK, worker_id="w1") == "retry"
    assert not any("UPDATE videos" in s for s in conn.sql)


def test_last_attempt_fails_the_video(monkeypatch):
    monkeypatch.setattr(settings, "MAX_ATTEMPTS", 2)
    conn = FakeConn([(2,)])                      # attempt 2 of 2
    assert worker.mark_failed(conn, TASK, worker_id="w1") == "gave up"
    assert any("UPDATE videos SET status = 'FAILED'" in s for s in conn.sql)


def test_mark_failed_leaves_a_reclaimed_segment_alone():
    conn = FakeConn([None])
    assert worker.mark_failed(conn, TASK, worker_id="w1") == "not ours"
    assert not any("UPDATE videos" in s for s in conn.sql)


# ------------------------------------------------------------------ real Postgres

needs_db = pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="needs the docker Postgres; RUN_DB_TESTS=1")


@pytest.fixture
def video():
    """A throwaway video with 2 PENDING segments. Deleted (with its segments) afterwards."""
    from vsearch.common.db import connect

    vid = str(uuid.uuid4())
    with connect() as conn:
        conn.execute("INSERT INTO videos (video_id, object_key, filename, duration_sec, status, config_version) "
                     "VALUES (%s, %s, 'recovery-test.mp4', 58, 'INDEXING', 'cfg')", (vid, f"test/{vid}"))
        for seg, (s, e) in enumerate([(0, 30), (28, 58)]):
            conn.execute("INSERT INTO segments (video_id, segment_id, start_sec, end_sec) VALUES (%s,%s,%s,%s)",
                         (vid, seg, s, e))
        conn.commit()
        yield conn, vid
        conn.rollback()
        conn.execute("DELETE FROM videos WHERE video_id = %s", (vid,))
        conn.commit()


def expire_lease(conn, vid, seg):
    """Pretend the worker holding this segment died long ago."""
    conn.execute("UPDATE segments SET updated_at = now() - interval '1 hour' WHERE video_id = %s AND segment_id = %s",
                 (vid, seg))
    conn.commit()


def status(conn, vid, seg):
    row = conn.execute("SELECT status, attempt, worker_id FROM segments WHERE video_id = %s AND segment_id = %s",
                       (vid, seg)).fetchone()
    conn.commit()
    return row


@needs_db
def test_claim_takes_pending_and_never_a_held_segment(video):
    conn, vid = video
    a = queue.claim(conn, "w1", vid)
    b = queue.claim(conn, "w2", vid)
    assert {a.segment_id, b.segment_id} == {0, 1} and a.attempt == b.attempt == 1
    assert queue.claim(conn, "w3", vid) is None          # both held, leases fresh
    assert queue.in_flight(conn, vid) == 2


@needs_db
def test_crashed_worker_segment_is_reclaimed_and_old_worker_is_fenced(video):
    conn, vid = video
    a = queue.claim(conn, "w1", vid)
    queue.claim(conn, "w1", vid)                           # w1 holds both
    expire_lease(conn, vid, a.segment_id)                  # ... and "dies" on the first
    b = queue.claim(conn, "w2", vid)
    assert (b.segment_id, b.attempt) == (a.segment_id, 2)
    assert status(conn, vid, a.segment_id) == ("PROCESSING", 2, "w2")
    with pytest.raises(worker.LostLease):                  # w1 was only slow and now tries to save: refused
        worker.finish_segment(conn, a, EMPTY, worker_id="w1")
    assert status(conn, vid, a.segment_id) == ("PROCESSING", 2, "w2")


@needs_db
def test_failed_segment_is_retried_until_max_attempts(video, monkeypatch):
    monkeypatch.setattr(settings, "MAX_ATTEMPTS", 2)
    conn, vid = video
    queue.claim(conn, "w0", vid)                           # take segment 0 out of the way (lease is fresh)
    t1 = queue.claim(conn, "w1", vid)
    assert worker.mark_failed(conn, t1, worker_id="w1") == "retry"
    t2 = queue.claim(conn, "w2", vid)
    assert (t2.segment_id, t2.attempt) == (t1.segment_id, 2)
    assert worker.mark_failed(conn, t2, worker_id="w2") == "gave up"
    assert queue.claim(conn, "w3", vid) is None            # FAILED for good
    assert conn.execute("SELECT status FROM videos WHERE video_id = %s", (vid,)).fetchone()[0] == "FAILED"


@needs_db
def test_abandoned_on_last_attempt_is_failed_not_retried(video, monkeypatch):
    monkeypatch.setattr(settings, "MAX_ATTEMPTS", 1)
    conn, vid = video
    queue.claim(conn, "w0", vid)
    t = queue.claim(conn, "w1", vid)
    expire_lease(conn, vid, t.segment_id)
    assert queue.claim(conn, "w2", vid) is None
    assert status(conn, vid, t.segment_id)[0] == "FAILED"
    assert conn.execute("SELECT status FROM videos WHERE video_id = %s", (vid,)).fetchone()[0] == "FAILED"


@needs_db
def test_done_segment_is_never_claimed_again(video):
    conn, vid = video
    t = queue.claim(conn, "w1", vid)
    worker.finish_segment(conn, t, EMPTY, worker_id="w1")
    expire_lease(conn, vid, t.segment_id)                  # even an old DONE row stays DONE
    other = queue.claim(conn, "w2", vid)
    assert other.segment_id != t.segment_id
    assert queue.claim(conn, "w3", vid) is None
