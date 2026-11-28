import pytest

from vsearch.common.contracts import Event, QueryPlan, Relation
from vsearch.search.rerank import chain_order, rerank


def two_events(max_gap=30.0):
    return QueryPlan([Event(1, "a", {"visual": 1.0}), Event(2, "b", {"visual": 1.0})],
                     [Relation(1, 2, max_gap)])


def c(t, score, video="A"):
    return (video, f"{video}.mp4", t, score)


KW = dict(lam=0.0, pad=0.0, frame_len=1.0)


def test_right_order_wins():
    # "b" is strongest BEFORE "a" at t=5, so only the a(20) -> b(30) pair is valid.
    cands = {1: [c(20, 0.3)], 2: [c(5, 0.9), c(30, 0.2)]}
    [m] = rerank(two_events(), cands, **KW)
    assert (m.start_sec, m.end_sec) == (20.0, 31.0)


def test_wrong_order_rejected():
    cands = {1: [c(50, 0.9)], 2: [c(10, 0.9)]}
    assert rerank(two_events(), cands, **KW) == []


def test_gap_limit_enforced():
    cands = {1: [c(10, 0.5)], 2: [c(100, 0.5)]}
    assert rerank(two_events(max_gap=30), cands, **KW) == []
    assert len(rerank(two_events(max_gap=90), cands, **KW)) == 1


def test_equal_timestamps_are_not_ordered():
    assert rerank(two_events(), {1: [c(10, 0.5)], 2: [c(10, 0.5)]}, **KW) == []


def test_events_in_different_videos_do_not_pair():
    assert rerank(two_events(), {1: [c(10, 0.5, "A")], 2: [c(15, 0.5, "B")]}, **KW) == []


def test_lambda_prefers_closer_pair():
    cands = {1: [c(10, 0.5)], 2: [c(12, 0.5), c(40, 0.52)]}
    [m] = rerank(two_events(), cands, lam=0.01, pad=0.0, frame_len=1.0, top_n=1)
    assert m.end_sec == 13.0                 # the close pair beats the slightly stronger far one


def test_pad_and_clamp_at_zero():
    [m] = rerank(two_events(), {1: [c(1, 0.5)], 2: [c(5, 0.5)]}, lam=0.0, pad=3.0, frame_len=1.0)
    assert (m.start_sec, m.end_sec) == (0.0, 9.0)


def test_three_event_chain():
    plan = QueryPlan([Event(i, str(i), {"visual": 1.0}) for i in (1, 2, 3)],
                     [Relation(2, 3, 20), Relation(1, 2, 20)])     # relations given out of order
    cands = {1: [c(10, 0.4)], 2: [c(20, 0.4)], 3: [c(30, 0.4)]}
    [m] = rerank(plan, cands, **KW)
    assert (m.start_sec, m.end_sec) == (10.0, 31.0)
    assert m.score == pytest.approx(1.2)


def test_overlapping_answers_collapse_and_distinct_ones_stay():
    cands = {1: [c(10, 0.5), c(11, 0.5), c(100, 0.4)], 2: [c(12, 0.5), c(105, 0.4)]}
    ms = rerank(two_events(), cands, **KW)
    assert [(m.start_sec, m.end_sec) for m in ms] == [(10.0, 13.0), (100.0, 106.0)]


def test_deterministic():
    cands = {1: [c(10, 0.5), c(11, 0.5)], 2: [c(20, 0.5), c(21, 0.5)]}
    assert rerank(two_events(), cands, **KW) == rerank(two_events(), cands, **KW)


def test_single_event_passes_through():
    plan = QueryPlan([Event(1, "a", {"visual": 1.0})], [])
    ms = rerank(plan, {1: [c(10, 0.5), c(50, 0.7)]}, **KW)
    assert [m.start_sec for m in ms] == [50.0, 10.0]


def test_bad_relations_rejected():
    ev = [Event(1, "a", {}), Event(2, "b", {}), Event(3, "c", {})]
    with pytest.raises(ValueError):
        chain_order(QueryPlan(ev, [Relation(1, 2, 5)]))                       # event 3 not linked
    with pytest.raises(ValueError):
        chain_order(QueryPlan(ev[:2], [Relation(1, 2, 5), Relation(2, 1, 5)]))  # cycle
