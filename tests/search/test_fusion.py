import pytest

from vsearch.search.fusion import fuse
from vsearch.search.grouping import group_hits

KW = dict(w_visual=0.8, w_speech=0.2, frame_len=1.0)


def test_no_speech_scales_visual_only():
    assert fuse([("A", "a", 5.0, 0.3)], [], **KW) == [("A", "a", 5.0, pytest.approx(0.24))]


def test_speech_boosts_overlapping_frame():
    out = fuse([("A", "a", 10.0, 0.3), ("A", "a", 50.0, 0.3)], [("A", "a", 9.0, 12.0, 2.0)], **KW)
    scores = {t: s for _, _, t, s in out}
    assert scores[10.0] == pytest.approx(0.8 * 0.3 + 0.2 * 1.0)     # best rank normalizes to 1
    assert scores[50.0] == pytest.approx(0.8 * 0.3)


def test_rank_is_normalized_per_query():
    speech = [("A", "a", 0.0, 1.0, 4.0), ("A", "a", 10.0, 11.0, 2.0)]
    out = {t: s for _, _, t, s in fuse([], speech, **KW)}
    assert out == {0.0: pytest.approx(0.2), 10.0: pytest.approx(0.1)}


def test_speech_only_piece_spans_its_duration():
    out = fuse([], [("A", "a", 30.0, 33.0, 0.9)], **KW)
    assert [t for _, _, t, _ in out] == [30.0, 31.0, 32.0]
    [m] = group_hits(out, merge_gap=2, frame_len=1.0)
    assert (m.start_sec, m.end_sec) == (30.0, 33.0)


def test_speech_does_not_cross_videos():
    out = fuse([("B", "b", 10.0, 0.3)], [("A", "a", 9.0, 12.0, 1.0)], **KW)
    assert [s for v, _, t, s in out if v == "B"] == [pytest.approx(0.24)]


def test_right_transcript_ranks_first():
    speech = [("A", "lecture", 100.0, 104.0, 0.2), ("A", "lecture", 300.0, 304.0, 0.9)]
    moments = group_hits(fuse([], speech, **KW), merge_gap=2, frame_len=1.0)
    assert moments[0].start_sec == 300.0
