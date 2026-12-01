"""T2: RabbitMQ backend. Unit tests always run; DB tests need RUN_DB_TESTS=1; broker tests need RUN_RABBIT_TESTS=1
(`docker compose up -d rabbitmq`). Broker tests use their own throwaway queues and delete them afterwards."""
import os
import uuid

import pytest

from vsearch.common.contracts import SegmentTask
from vsearch.pipeline import settings, worker
from vsearch.pipeline.queue import messages
from vsearch.pipeline.queue import postgres as queue

TASK = SegmentTask(str(uuid.uuid4()), 3, 84.0, 90.0, "raw/x/original.mp4", 0, "clip=...;fps=1")


def test_message_round_trip_carries_a_pointer_not_the_attempt():
    back = messages.decode(messages.encode(TASK))
    assert back == TASK                                   # attempt is 0 both ways: the DB sets it at claim time
    assert b"raw/x/original.mp4" in messages.encode(TASK)


@pytest.mark.parametrize("outcome,action", [
    ("done", "ack"), ("lost", "ack"), ("not ours", "ack"), ("skip", "ack"),
    ("retry", "requeue"), ("gave up", "dead-letter"),
])
def test_every_outcome_maps_to_an_ack_decision(outcome, action):
    assert worker.ACK[outcome] == action


def test_deliver_skips_duplicate_and_dead_letters_exhausted(monkeypatch):
    body = messages.encode(TASK)
    monkeypatch.setattr(queue, "claim_segment", lambda conn, w, v, s: "done")
    assert worker._deliver(None, body) == "skip"
    monkeypatch.setattr(queue, "claim_segment", lambda conn, w, v, s: "missing")
    assert worker._deliver(None, body) == "skip"
    monkeypatch.setattr(queue, "claim_segment", lambda conn, w, v, s: "gave up")
    assert worker._deliver(None, body) == "gave up"


def test_deliver_handles_a_claimed_segment(monkeypatch):
    claimed = SegmentTask(TASK.video_id, 3, 84.0, 90.0, "raw/x/original.mp4", 2, "cfg")
    monkeypatch.setattr(queue, "claim_segment", lambda conn, w, v, s: claimed)
    seen = []
    monkeypatch.setattr(worker, "handle", lambda conn, t: seen.append(t) or "done")
    assert worker._deliver(None, messages.encode(TASK)) == "done"
    assert seen == [claimed]


# ------------------------------------------------------------------ Postgres: claim_segment

needs_db = pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="needs the docker Postgres; RUN_DB_TESTS=1")


@pytest.fixture
def video():
    from vsearch.common.db import connect

    vid = str(uuid.uuid4())
    with connect() as conn:
        conn.execute("INSERT INTO videos (video_id, object_key, filename, duration_sec, status, config_version) "
                     "VALUES (%s, %s, 'rabbit-test.mp4', 30, 'INDEXING', 'cfg')", (vid, f"test/{vid}"))
        conn.execute("INSERT INTO segments (video_id, segment_id, start_sec, end_sec) VALUES (%s, 0, 0, 30)", (vid,))
        conn.commit()
        yield conn, vid
        conn.rollback()
        conn.execute("DELETE FROM videos WHERE video_id = %s", (vid,))
        conn.commit()


@needs_db
def test_claim_segment_takes_over_and_fences(video):
    conn, vid = video
    a = queue.claim_segment(conn, "w1", vid, 0)
    b = queue.claim_segment(conn, "w2", vid, 0)          # redelivered after w1's connection died
    assert (a.attempt, b.attempt) == (1, 2)
    from vsearch.common.contracts import SegmentResult
    with pytest.raises(worker.LostLease):
        worker.finish_segment(conn, a, SegmentResult([], [], {}), worker_id="w1")


@needs_db
def test_claim_segment_reports_done_missing_and_gives_up(video, monkeypatch):
    conn, vid = video
    assert queue.claim_segment(conn, "w1", str(uuid.uuid4()), 0) == "missing"
    monkeypatch.setattr(settings, "MAX_ATTEMPTS", 1)
    queue.claim_segment(conn, "w1", vid, 0)               # attempt 1 of 1; the worker "crashes"
    assert queue.claim_segment(conn, "w2", vid, 0) == "gave up"
    assert conn.execute("SELECT status FROM videos WHERE video_id = %s", (vid,)).fetchone()[0] == "FAILED"


@needs_db
def test_claim_segment_drops_a_duplicate_for_a_done_segment(video):
    from vsearch.common.contracts import SegmentResult
    conn, vid = video
    t = queue.claim_segment(conn, "w1", vid, 0)
    worker.finish_segment(conn, t, SegmentResult([], [], {}), worker_id="w1")
    assert queue.claim_segment(conn, "w2", vid, 0) == "done"


# ------------------------------------------------------------------ real broker

needs_rabbit = pytest.mark.skipif(os.getenv("RUN_RABBIT_TESTS") != "1",
                                  reason="needs RabbitMQ (docker compose up -d rabbitmq); RUN_RABBIT_TESTS=1")


@pytest.fixture
def test_queue():
    from vsearch.pipeline.queue import rabbitmq
    name = f"test_{uuid.uuid4().hex[:8]}"
    yield name
    conn = rabbitmq.connect()
    ch = conn.channel()
    ch.queue_delete(name)
    ch.queue_delete(f"{name}_dlq")
    conn.close()


@needs_rabbit
def test_full_queue_refuses_publish(test_queue, monkeypatch):
    from vsearch.pipeline.queue import rabbitmq
    monkeypatch.setattr(settings, "QUEUE_MAX_LENGTH", 2)
    conn = rabbitmq.connect()
    try:
        tasks = [SegmentTask(TASK.video_id, i, 0, 1, "k", 0, "") for i in range(3)]
        with pytest.raises(rabbitmq.QueueFull):
            rabbitmq.publish(tasks, test_queue, connection=conn)
        q = conn.channel().queue_declare(test_queue, passive=True).method
        assert q.message_count == 2                       # the first two were accepted, the third refused
    finally:
        conn.close()


@needs_rabbit
def test_nack_without_requeue_goes_to_the_dead_letter_queue(test_queue, monkeypatch):
    from vsearch.pipeline.queue import rabbitmq
    monkeypatch.setattr(settings, "QUEUE_MAX_LENGTH", 100)
    conn = rabbitmq.connect()
    try:
        rabbitmq.publish([TASK], test_queue, connection=conn)
        ch = conn.channel()
        method, _, body = ch.basic_get(test_queue)
        assert messages.decode(body) == TASK
        ch.basic_nack(method.delivery_tag, requeue=False)          # what a worker does on 'gave up'
        conn.process_data_events(time_limit=0.5)
        _, _, dead = ch.basic_get(f"{test_queue}_dlq", auto_ack=True)
        assert dead is not None and messages.decode(dead) == TASK
    finally:
        conn.close()
