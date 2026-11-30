from eval import charades_levels as cl
from vsearch.search.planner import validate_plan

CLASSES = {"c1": "Opening a door", "c2": "Walking through a doorway", "c3": "Someone is awakening somewhere",
           "c4": "Holding a laptop"}


def test_parse_actions_sorted():
    assert cl.parse_actions("c2 5.0 9.0;c1 0.00 4.5;") == [("c1", 0.0, 4.5), ("c2", 5.0, 9.0)]


def test_phrase():
    assert cl.phrase("Opening a door") == "a person opening a door"
    assert cl.phrase("Someone is awakening somewhere") == "a person is awakening somewhere"


def test_sequential_pairs_rules():
    acts = [("c1", 0.0, 4.0), ("c2", 5.0, 9.0), ("c1", 30.0, 34.0), ("c4", 3.0, 8.0)]
    pairs = cl.sequential_pairs(sorted(acts, key=lambda a: a[1]))
    assert (("c1", 0.0, 4.0), ("c2", 5.0, 9.0)) in pairs
    assert not any(a[0] == b[0] for a, b in pairs)                       # same class never pairs
    assert not any(b[1] - a[2] > cl.MAX_GAP_SEC for a, b in pairs)       # gap limit
    assert not any(b[1] < a[2] for a, b in pairs)                        # B must start after A ends


def test_simultaneous_pairs_need_overlap():
    acts = [("c1", 0.0, 10.0), ("c4", 4.0, 9.0), ("c2", 9.5, 12.0)]
    assert cl.simultaneous_pairs(acts) == [(("c1", 0.0, 10.0), ("c4", 4.0, 9.0))]


def test_temporal_query_truth_and_plan_are_valid():
    q = cl.temporal_query("ct001", "V", ("c1", 0.0, 4.0), ("c2", 5.0, 9.0), CLASSES)
    assert q["query"] == "a person opening a door and then walking through a doorway"
    assert (q["start_sec"], q["end_sec"], q["video"]) == (0.0, 9.0, "V.mp4")
    plan = validate_plan(q["plan"])                                       # the planner's own validator accepts it
    assert [e.id for e in plan.events] == [1, 2] and plan.relations[0].max_gap_sec == 16.0


def test_compositional_query_truth_is_the_overlap():
    q = cl.compositional_query("cc001", "V", ("c1", 0.0, 10.0), ("c4", 4.0, 9.0), CLASSES)
    assert (q["start_sec"], q["end_sec"]) == (4.0, 9.0) and q["level"] == "compositional"
    assert len(validate_plan(q["plan"]).events) == 1


def test_build_is_deterministic_one_per_video():
    rows = {f"V{i}": {"actions": "c1 0.00 4.00;c2 5.00 9.00;c4 1.00 3.50", "length": "40"} for i in range(10)}
    a = cl.build(rows, CLASSES, list(rows), seed=1, n_each=5)
    assert a == cl.build(rows, CLASSES, list(rows), seed=1, n_each=5)
    assert len(a) == 10 and len({(q["level"], q["video"]) for q in a}) == 10
    assert all(q["end_sec"] > q["start_sec"] for q in a)


def test_joined_phrases_read_naturally():
    assert cl.tail("a person is eating something") == "eating something"
    assert cl.tail("a person holding a laptop") == "holding a laptop"
    q = cl.temporal_query("ct", "V", ("c4", 0.0, 4.0), ("c3", 5.0, 9.0), CLASSES)
    assert q["query"] == "a person holding a laptop and then awakening somewhere"


def test_long_truth_spans_are_skipped():
    # The only sequential pair spans 0-9 s. In a 20 s clip that is 45% (too long); in a 40 s clip it is 22%.
    short = {"V": {"actions": "c1 0.00 4.00;c2 5.00 9.00", "length": "20"}}
    longer = {"V": {"actions": "c1 0.00 4.00;c2 5.00 9.00", "length": "40"}}
    assert cl.build(short, CLASSES, ["V"], n_each=5) == []
    assert [q["level"] for q in cl.build(longer, CLASSES, ["V"], n_each=5)] == ["temporal"]
