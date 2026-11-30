from vsearch.search.timeline import build_timeline, merge_speech, merge_visual


def test_visual_runs_split_on_big_gaps():
    ts = [0.0, 1.0, 2.0, 30.0, 31.0]
    assert merge_visual(ts, max_gap=5, frame_len=1.0) == [(0.0, 3.0), (30.0, 32.0)]


def test_visual_joins_across_segment_overlap_duplicates():
    # timestamps 29 and 30 were indexed by two overlapping segments -> still one run
    assert merge_visual([28.0, 29.0, 29.0, 30.0, 31.0], max_gap=2, frame_len=1.0) == [(28.0, 32.0)]


def test_visual_empty():
    assert merge_visual([], 5, 1.0) == []


def test_sentence_cut_by_segment_boundary_becomes_one_interval():
    pieces = [(0, 50.0, 59.9, "so the deadlock happens when"), (1, 60.0, 64.0, "two threads wait forever")]
    assert merge_speech(pieces, 0.5) == [(50.0, 64.0, "so the deadlock happens when two threads wait forever")]


def test_same_segment_pieces_stay_separate():
    pieces = [(0, 10.0, 12.0, "hello"), (0, 12.0, 14.0, "world")]
    assert len(merge_speech(pieces, 0.5)) == 2


def test_far_pieces_across_segments_stay_separate():
    pieces = [(0, 10.0, 12.0, "hello"), (1, 60.0, 62.0, "world")]
    assert len(merge_speech(pieces, 0.5)) == 2


def test_exact_duplicates_collapse():
    pieces = [(0, 58.0, 60.0, "same words"), (1, 58.0, 60.0, "same words")]
    assert merge_speech(pieces, 0.5) == [(58.0, 60.0, "same words")]


def test_blank_text_ignored_and_no_audio_gives_nothing():
    assert merge_speech([(0, 1.0, 2.0, "  ")], 0.5) == []
    assert merge_speech([], 0.5) == []


class FakeConn:
    """Tiny in-memory stand-in for the three tables build_timeline touches."""
    def __init__(self, frames, transcripts):
        self.frames, self.transcripts, self.timeline, self.windows = frames, transcripts, [], []
        self._result = []

    def execute(self, sql, params=()):
        if sql.startswith("SELECT timestamp_sec"):
            self._result = [(t,) for t in self.frames]
        elif sql.startswith("SELECT segment_id"):
            self._result = list(self.transcripts)
        elif sql.startswith("DELETE FROM timeline"):
            self.timeline = []
        elif sql.startswith("INSERT INTO timeline"):
            self.timeline.append(tuple(params))
        elif sql.startswith("DELETE FROM speech_windows"):
            self.windows = []
        elif sql.startswith("INSERT INTO speech_windows"):
            self.windows.append(tuple(params))
        return self

    def fetchall(self):
        return self._result


def test_build_timeline_is_idempotent_and_joins_boundary_pieces():
    conn = FakeConn(frames=[0.0, 1.0, 2.0],
                    transcripts=[(0, 1.0, 2.9, "a sentence cut"), (1, 3.0, 4.0, "by the boundary")])
    build_timeline(conn, "V")
    first = list(conn.timeline)
    build_timeline(conn, "V")
    assert conn.timeline == first
    assert ("V", 0.0, 3.0, "visual", None) in first
    assert ("V", 1.0, 4.0, "speech", "a sentence cut by the boundary") in first
    assert len(first) == 2
