import pytest

from vsearch.search import retrieve, settings
from vsearch.search.timeline import build_timeline, make_windows

SENTENCES = [(0.0, 2.0, "one"), (2.0, 4.0, "two"), (12.0, 14.0, "three"), (22.0, 24.0, "four")]


def test_each_sentence_lands_in_overlapping_windows():
    w = make_windows(SENTENCES, window_sec=20, stride_sec=10)
    texts = [t for _, _, t in w]
    assert "one two three" in texts                     # window [0,20): midpoints 1, 3, 13
    assert "three four" in texts                        # window [10,30): midpoints 13, 23
    assert all(any(s in t.split() for t in texts) for s in ("one", "two", "three", "four"))


def test_window_bounds_follow_the_sentences_not_the_nominal_window():
    w = dict(((s, e), t) for s, e, t in make_windows(SENTENCES, 20, 10))
    assert (0.0, 14.0) in w and (12.0, 24.0) in w


def test_sparse_speech_does_not_produce_duplicates_or_empty_windows():
    w = make_windows([(0.0, 2.0, "hello"), (95.0, 97.0, "later")], 20, 10)
    assert w == [(0.0, 2.0, "hello"), (95.0, 97.0, "later")]


def test_no_speech_no_windows():
    assert make_windows([], 20, 10) == []


def test_windows_are_deterministic_and_sorted():
    a = make_windows(list(reversed(SENTENCES)), 20, 10)
    assert a == make_windows(SENTENCES, 20, 10) and a == sorted(a)


class FakeConn:
    def __init__(self, frames, transcripts):
        self.frames, self.transcripts, self.windows = frames, transcripts, []

    def execute(self, sql, params=()):
        if sql.startswith("SELECT timestamp_sec"):
            self._r = [(t,) for t in self.frames]
        elif sql.startswith("SELECT segment_id"):
            self._r = list(self.transcripts)
        elif sql.startswith("DELETE FROM speech_windows"):
            self.windows = []
        elif sql.startswith("INSERT INTO speech_windows"):
            self.windows.append(tuple(params))
        return self

    def fetchall(self):
        return self._r


def test_build_timeline_writes_windows_and_is_idempotent():
    conn = FakeConn([0.0], [(0, 0.0, 2.0, "alpha beta"), (0, 3.0, 5.0, "gamma delta")])
    build_timeline(conn, "V")
    first = list(conn.windows)
    build_timeline(conn, "V")
    assert conn.windows == first and first == [("V", 0.0, 5.0, "alpha beta gamma delta")]


class QueryConn:
    """Records which SQL ran; windows/pieces return the given rows."""
    def __init__(self, windows, pieces):
        self.windows, self.pieces, self.asked = windows, pieces, []

    def execute(self, sql, params):
        self.asked.append("windows" if "speech_windows" in sql else "pieces")
        self._r = self.windows if "speech_windows" in sql else self.pieces
        return self

    def fetchall(self):
        return self._r


WIN = [("A", "a.mp4", 10.0, 30.0, 0.5)]
PIECE = [("A", "a.mp4", 12.0, 14.0, 0.2)]


def test_transcripts_prefers_windows(monkeypatch):
    monkeypatch.setattr(settings, "SPEECH_WINDOWS", True)
    conn = QueryConn(WIN, PIECE)
    assert retrieve.transcripts(conn, "x") == WIN and conn.asked == ["windows"]


def test_transcripts_falls_back_to_pieces_when_no_window_matches(monkeypatch):
    monkeypatch.setattr(settings, "SPEECH_WINDOWS", True)
    conn = QueryConn([], PIECE)
    assert retrieve.transcripts(conn, "x") == PIECE and conn.asked == ["windows", "pieces"]


def test_windows_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "SPEECH_WINDOWS", False)
    conn = QueryConn(WIN, PIECE)
    assert retrieve.transcripts(conn, "x") == PIECE and conn.asked == ["pieces"]


def test_windows_sql_matches_any_word_and_can_filter_one_video():
    sql = retrieve.WINDOWS_SQL
    assert "websearch_to_tsquery" not in sql and "'|'" in sql and "v.filename = %(fn)s" in sql
