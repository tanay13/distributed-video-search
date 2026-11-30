"""search() with the planner, per-event retrieval, fusion and the reranker, on a fake database."""
from contextlib import contextmanager

import numpy as np
import pytest

from vsearch.common.contracts import Event, QueryPlan, Relation
from vsearch.search import planner, service


class FakeConn:
    """Frame / transcript rows per event description. embed_text is patched to return the description,
    so the query parameter tells the fake which event is being asked about."""
    def __init__(self, frames, speech):
        self.frames, self.speech, self._cur = frames, speech, []

    def execute(self, sql, params):
        if ("transcripts" in sql or "speech_windows" in sql):
            self._cur = self.speech.get(params["text"], [])
        else:
            self._cur = self.frames.get(params["q"], [])
        return self

    def fetchall(self):
        return self._cur


def setup(monkeypatch, frames, speech=None, plan=None):
    conn = FakeConn(frames, speech or {})

    @contextmanager
    def fake_connect():
        yield conn

    monkeypatch.setattr(service, "connect", fake_connect)
    monkeypatch.setattr(service.embedder, "embed_text", lambda text: text)
    if plan is not None:
        monkeypatch.setattr(planner, "plan_query", lambda q: plan)


def ev(i, text, v=1.0, s=0.0):
    return Event(i, text, {"visual": v, "speech": s})


def two_step(gap=60):
    return QueryPlan([ev(1, "exits car"), ev(2, "enters building")], [Relation(1, 2, gap)])


def f(t, score, video="A"):
    return (video, f"{video}.mp4", t, score)


def test_ordered_query_keeps_only_the_right_order(monkeypatch):
    # In video A the building comes AFTER the car (right). In video B it comes before (wrong).
    frames = {"exits car": [f(10, 0.40), f(100, 0.40, "B")],
              "enters building": [f(30, 0.40), f(50, 0.40, "B")]}
    setup(monkeypatch, frames, plan=two_step())
    moments = service.search("exits a car then enters a building")
    assert [(m.video_id, m.start_sec) for m in moments] == [("A", 9.0)]


def test_gap_limit_from_plan_is_respected(monkeypatch):
    frames = {"exits car": [f(10, 0.4)], "enters building": [f(200, 0.4)]}
    setup(monkeypatch, frames, plan=two_step(gap=60))
    assert service.search_with_plan("q", two_step(gap=60)) == []      # 190 s apart > 60 s limit: no ordered match
    assert service.search("exits a car then enters a building") == []  # fallback finds nothing either


def test_fallback_to_single_event_when_order_unsatisfied(monkeypatch):
    q = "exits a car then enters a building"
    frames = {"exits car": [f(100, 0.4)], "enters building": [f(10, 0.4)],   # wrong order
              q: [f(55, 0.35)]}                                               # whole-query frames
    setup(monkeypatch, frames, plan=two_step())
    moments = service.search(q)
    assert [(m.start_sec, m.end_sec) for m in moments] == [(55.0, 56.0)]


def test_search_with_plan_can_force_frame_only(monkeypatch):
    frames = {"exits car": [f(100, 0.4)], "enters building": [f(10, 0.4)]}
    setup(monkeypatch, frames)
    only_first = QueryPlan([ev(1, "exits car")], [])
    assert [m.start_sec for m in service.search_with_plan("q", only_first)] == [100.0]


def test_flat_pictures_let_speech_decide_the_bounds(monkeypatch):
    # Every frame scores about the same (picture says nothing). Speech matched 35-51 s.
    frames = {"deadlock": [f(float(t), 0.130 + 0.0001 * t) for t in range(0, 120, 2)]}
    speech = {"deadlock": [("A", "a.mp4", 35.0, 51.0, 0.9)]}
    setup(monkeypatch, frames, speech, plan=QueryPlan([ev(1, "deadlock", 0.5, 0.5)], []))
    [m] = service.search("deadlock")
    assert (m.start_sec, m.end_sec) == (35.0, 51.0)


def test_informative_pictures_are_kept_next_to_speech(monkeypatch):
    frames = {"red car": [f(10, 0.40), f(11, 0.39), f(90, 0.20)]}      # clear visual winner at 10-11 s
    speech = {"red car": [("A", "a.mp4", 10.0, 12.0, 0.9)]}
    setup(monkeypatch, frames, speech, plan=QueryPlan([ev(1, "red car", 0.8, 0.2)], []))
    [m] = service.search("red car")
    assert (m.start_sec, m.end_sec) == (10.0, 12.0)


def test_event_weights_change_the_winner(monkeypatch):
    frames = {"x": [f(10, 0.42, "V"), f(10, 0.38, "S"), f(60, 0.30, "S")]}   # V looks best, S is spoken
    speech = {"x": [("S", "S.mp4", 9.0, 12.0, 1.0)]}
    for weights, first in [((1.0, 0.0), "V"), ((0.2, 0.8), "S")]:
        setup(monkeypatch, frames, speech, plan=QueryPlan([ev(1, "x", *weights)], []))
        assert service.search("x")[0].video_id == first


def test_no_hits_anywhere(monkeypatch):
    setup(monkeypatch, {}, plan=two_step())
    assert service.search("anything") == []


def test_top_k_applies_to_ordered_results(monkeypatch):
    frames = {"exits car": [f(10, 0.4), f(200, 0.4)], "enters building": [f(30, 0.4), f(220, 0.4)]}
    setup(monkeypatch, frames, plan=two_step())
    assert len(service.search("q", top_k=1)) == 1
    assert len(service.search("q", top_k=5)) == 2
