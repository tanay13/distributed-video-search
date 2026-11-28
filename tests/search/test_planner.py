import json
from types import SimpleNamespace

import pytest

from vsearch.search import planner
from vsearch.search.planner import PlanError, default_plan, parse_plan, plan_query, validate_plan

SIMPLE = {"events": [{"id": 1, "description": "a red car", "weights": {"visual": 0.8, "speech": 0.2}}],
          "relations": []}
TEMPORAL = {
    "events": [{"id": 1, "description": "person exits red car", "weights": {"visual": 0.8, "speech": 0.2}},
               {"id": 2, "description": "person enters building", "weights": {"visual": 0.9, "speech": 0.1}}],
    "relations": [{"before": 1, "after": 2, "max_gap_sec": 60}],
}
COMPOSITIONAL = {"events": [{"id": 1, "description": "speaker says deadlock while a diagram is shown",
                             "weights": {"visual": 0.3, "speech": 0.7}}], "relations": []}


class FakeClient:
    """Stands in for anthropic.Anthropic: returns the given text, or raises."""
    def __init__(self, text=None, stop_reason="end_turn", error=None):
        self.calls, self._text, self._stop, self._error = [], text, stop_reason, error
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return SimpleNamespace(stop_reason=self._stop, content=[SimpleNamespace(type="text", text=self._text)])


@pytest.fixture(autouse=True)
def fresh_cache():
    planner.clear_cache()


def test_simple_query_plan():
    plan = validate_plan(SIMPLE)
    assert [e.description for e in plan.events] == ["a red car"] and plan.relations == []


def test_temporal_query_plan():
    plan = validate_plan(TEMPORAL)
    assert [(r.before, r.after, r.max_gap_sec) for r in plan.relations] == [(1, 2, 60.0)]


def test_compositional_query_plan_and_weights_normalized():
    plan = validate_plan(COMPOSITIONAL)
    assert plan.events[0].weights == pytest.approx({"visual": 0.3, "speech": 0.7})
    odd = json.loads(json.dumps(SIMPLE)); odd["events"][0]["weights"] = {"visual": 0.4, "speech": 0.4}
    assert validate_plan(odd).events[0].weights == pytest.approx({"visual": 0.5, "speech": 0.5})


def mutate(base, fn):
    d = json.loads(json.dumps(base)); fn(d); return d


@pytest.mark.parametrize("bad", [
    [], "x", {"events": []},
    {"events": [], "relations": []},
    mutate(SIMPLE, lambda d: d.update(extra=1)),
    mutate(SIMPLE, lambda d: d["events"][0].update(description="  ")),
    mutate(SIMPLE, lambda d: d["events"][0].update(id="1")),
    mutate(SIMPLE, lambda d: d["events"][0].update(id=True)),
    mutate(SIMPLE, lambda d: d["events"][0]["weights"].update(visual=1.5)),
    mutate(SIMPLE, lambda d: d["events"][0]["weights"].update(visual=0, speech=0)),
    mutate(SIMPLE, lambda d: d["events"][0]["weights"].pop("speech")),
    mutate(TEMPORAL, lambda d: d["relations"][0].update(max_gap_sec=0)),
    mutate(TEMPORAL, lambda d: d["relations"][0].update(max_gap_sec=-5)),
    mutate(TEMPORAL, lambda d: d["relations"][0].update(after=9)),           # unknown event
    mutate(TEMPORAL, lambda d: d["relations"].append({"before": 2, "after": 1, "max_gap_sec": 5})),   # cycle
    mutate(TEMPORAL, lambda d: d["relations"].clear()),                      # two events, not linked
    mutate(TEMPORAL, lambda d: d["events"][1].update(id=1)),                 # duplicate id
    {"events": [dict(SIMPLE["events"][0], id=i) for i in range(1, 10)], "relations": []},   # too many events
])
def test_invalid_plans_rejected(bad):
    with pytest.raises(PlanError):
        validate_plan(bad)


def test_non_json_rejected():
    with pytest.raises(PlanError):
        parse_plan("here is your plan: {")


def test_default_plan_is_one_event():
    plan = default_plan("  find the red car ")
    assert len(plan.events) == 1 and plan.relations == [] and plan.events[0].description == "find the red car"
    assert sum(plan.events[0].weights.values()) == pytest.approx(1.0)


def test_plan_query_uses_model_answer():
    client = FakeClient(json.dumps(TEMPORAL))
    plan = plan_query("person exits a red car then enters the building", client=client)
    assert len(plan.events) == 2 and len(plan.relations) == 1
    sent = client.calls[0]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert "tool_choice" not in sent and "temperature" not in sent       # rejected by current models


@pytest.mark.parametrize("client", [
    FakeClient("not json"),
    FakeClient(json.dumps({"events": [], "relations": []})),
    FakeClient(None, stop_reason="refusal"),
    FakeClient(json.dumps(TEMPORAL), stop_reason="max_tokens"),
    FakeClient(error=TimeoutError("slow")),
    FakeClient(error=RuntimeError("no api key")),
])
def test_any_failure_falls_back_to_one_event(client):
    plan = plan_query("two things happen", client=client)
    assert [e.description for e in plan.events] == ["two things happen"] and plan.relations == []


def test_fallback_is_not_cached_but_good_plans_are():
    bad = FakeClient("nope")
    plan_query("q one", client=bad); plan_query("q one", client=bad)
    assert len(bad.calls) == 2                      # failure -> asked again next time
    good = FakeClient(json.dumps(SIMPLE))
    plan_query("Q  One", client=good); plan_query("q one", client=good)
    assert len(good.calls) == 1                     # same query (case/space-insensitive) -> cached


def test_empty_query_never_calls_the_model():
    client = FakeClient(json.dumps(SIMPLE))
    assert plan_query("   ", client=client).events[0].description == ""
    assert client.calls == []
