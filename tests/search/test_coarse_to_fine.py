import numpy as np

from vsearch.search import retrieve, settings


class FakeConn:
    """Answers the scene query and the plain frame query differently, and records what was asked."""
    def __init__(self, scene_rows, frame_rows):
        self.scene_rows, self.frame_rows, self.asked = scene_rows, frame_rows, []
        self._cur = []

    def execute(self, sql, params):
        kind = "scenes" if "top_scenes" in sql else "frames"
        self.asked.append((kind, params))
        self._cur = self.scene_rows if kind == "scenes" else self.frame_rows
        return self

    def fetchall(self):
        return self._cur


Q = np.zeros(512, dtype=np.float32)
SCENE_HIT = [("A", "a.mp4", 12.0, 0.4)]
FRAME_HIT = [("A", "a.mp4", 99.0, 0.3)]


def test_uses_scenes_first(monkeypatch):
    monkeypatch.setattr(settings, "COARSE_TO_FINE", True)
    conn = FakeConn(SCENE_HIT, FRAME_HIT)
    assert retrieve.visual_candidates(conn, Q) == SCENE_HIT
    assert [k for k, _ in conn.asked] == ["scenes"]                  # never scanned every frame


def test_passes_scene_and_frame_limits(monkeypatch):
    conn = FakeConn(SCENE_HIT, [])
    retrieve.frames_in_top_scenes(conn, Q, n=7, scenes=3)
    assert conn.asked[0][1]["n"] == 7 and conn.asked[0][1]["scenes"] == 3


def test_falls_back_to_all_frames_when_no_scenes(monkeypatch):
    monkeypatch.setattr(settings, "COARSE_TO_FINE", True)
    conn = FakeConn([], FRAME_HIT)                                    # SCENES=false or not finalized yet
    assert retrieve.visual_candidates(conn, Q) == FRAME_HIT
    assert [k for k, _ in conn.asked] == ["scenes", "frames"]


def test_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "COARSE_TO_FINE", False)
    conn = FakeConn(SCENE_HIT, FRAME_HIT)
    assert retrieve.visual_candidates(conn, Q) == FRAME_HIT
    assert [k for k, _ in conn.asked] == ["frames"]


def test_sql_orders_by_cosine_distance_and_skips_unsceneed_frames():
    sql = retrieve.SCENE_FRAMES_SQL
    assert "FROM scenes" in sql and "ORDER BY s.embedding <=> %(q)s" in sql      # same operator as frames
    assert "JOIN frames f ON f.video_id = t.video_id AND f.scene_id = t.scene_id" in sql
