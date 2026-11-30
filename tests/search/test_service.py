"""search() end to end with a fake database and a fake embedder (no Postgres, no CLIP)."""
from contextlib import contextmanager

import numpy as np

from vsearch.search import retrieve, service


class FakeConn:
    def __init__(self, rows, speech=()):
        self.rows, self.speech, self.last_params, self._cur = rows, list(speech), None, None

    def execute(self, sql, params):
        self.last_params = params
        self._cur = self.speech if ("transcripts" in sql or "speech_windows" in sql) else self.rows
        return self

    def fetchall(self):
        return self._cur


def _patch(monkeypatch, rows, speech=()):
    conn = FakeConn(rows, speech)

    @contextmanager
    def fake_connect():
        yield conn

    monkeypatch.setattr(service, "connect", fake_connect)
    monkeypatch.setattr(service.embedder, "embed_text", lambda q: np.zeros(512, dtype=np.float32))
    return conn


def test_search_groups_hits_into_moments(monkeypatch):
    rows = [("A", "a.mp4", 12.0, 0.32), ("A", "a.mp4", 13.0, 0.31), ("A", "a.mp4", 40.0, 0.30)]
    _patch(monkeypatch, rows)
    moments = service.search("a red car", top_k=5)
    assert [(m.video_id, m.start_sec, m.end_sec) for m in moments] == [("A", 12.0, 14.0), ("A", 40.0, 41.0)]


def test_search_respects_top_k(monkeypatch):
    rows = [("A", "a.mp4", 10.0, 0.32), ("A", "a.mp4", 40.0, 0.31), ("A", "a.mp4", 70.0, 0.30)]
    _patch(monkeypatch, rows)
    assert len(service.search("x", top_k=2)) == 2


def test_search_drops_weak_hits(monkeypatch):
    rows = [("A", "a.mp4", 10.0, 0.40), ("A", "a.mp4", 50.0, 0.10)]   # second is far below best
    _patch(monkeypatch, rows)
    assert [m.start_sec for m in service.search("x")] == [10.0]


def test_search_no_frames_returns_empty(monkeypatch):
    _patch(monkeypatch, [])
    assert service.search("x") == []


def test_frames_passes_candidate_limit(monkeypatch):
    conn = FakeConn([])
    retrieve.frames(conn, np.zeros(512), n=7)
    assert conn.last_params["n"] == 7


def test_keep_near_best():
    hits = [("A", "a", 1.0, 0.30), ("A", "a", 2.0, 0.27), ("A", "a", 3.0, 0.10)]
    assert [h[2] for h in retrieve.keep_near_best(hits, 0.05)] == [1.0, 2.0]
    assert retrieve.keep_near_best([], 0.05) == []


def test_speech_match_is_found_without_visual_hits(monkeypatch):
    # "where does he say deadlock": CLIP finds nothing, one transcript piece 30-33s matches.
    _patch(monkeypatch, [], speech=[("A", "a.mp4", 30.0, 33.0, 0.9)])
    [m] = service.search("deadlock")
    assert (m.video_id, m.start_sec, m.end_sec) == ("A", 30.0, 33.0)


def test_speech_boosts_the_visual_hit_it_overlaps(monkeypatch):
    rows = [("B", "b.mp4", 20.0, 0.40), ("A", "a.mp4", 10.0, 0.37), ("A", "a.mp4", 60.0, 0.30)]
    _patch(monkeypatch, rows, speech=[("A", "a.mp4", 9.0, 12.0, 0.5)])
    assert [m.video_id for m in service.search("x")] == ["A", "B"]     # A wins thanks to speech


def test_transcript_query_matches_any_word_not_all():
    # Regression: websearch_to_tsquery ANDs every word, so "where does he say deadlock" matched nothing
    # when the speaker never said "say". The SQL must turn the ANDs into ORs.
    assert "websearch_to_tsquery" not in retrieve.TRANSCRIPTS_SQL
    assert "'|'" in retrieve.TRANSCRIPTS_SQL
