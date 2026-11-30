import pytest

from eval import experiment_c as ec
from eval import metrics


def test_wilson_interval_basics():
    lo, hi = ec.wilson(0, 10)
    assert lo == 0.0 and 0.2 < hi < 0.4                    # 0/10 still allows about 28%
    lo, hi = ec.wilson(5, 10)
    assert 0.2 < lo < 0.3 and 0.7 < hi < 0.8
    assert ec.wilson(0, 0) == (0.0, 1.0)
    lo, hi = ec.wilson(100, 100)
    assert hi == pytest.approx(1.0) and lo > 0.95


def test_wilson_shrinks_with_more_data():
    w_small = ec.wilson(5, 10)
    w_big = ec.wilson(500, 1000)
    assert (w_big[1] - w_big[0]) < (w_small[1] - w_small[0]) / 5


def row(qid, level, hit):
    return {"id": qid, "level": level, "recall@1_iou0.5": hit, "recall@5_iou0.5": hit, "iou_at_1": 0.5 if hit else 0.0,
            "video_hit@5": True}


def test_paired_counts():
    a = [row("1", "x", True), row("2", "x", True), row("3", "x", False), row("4", "x", False)]
    b = [row("1", "x", True), row("2", "x", False), row("3", "x", True), row("4", "x", False)]
    assert ec.paired(a, b, "recall@1_iou0.5") == {"both": 1, "a_only": 1, "b_only": 1, "neither": 1}


def test_with_plans_adds_one_event_plans_and_keeps_existing():
    own = {"events": [{"id": 1, "description": "x", "weights": {"visual": 1.0, "speech": 0.0}}], "relations": []}
    qs = ec.with_plans([{"id": "a", "query": "red car"}, {"id": "b", "query": "z", "plan": own}])
    assert qs[1]["plan"] is own
    plan = qs[0]["plan"]
    assert plan["events"][0]["description"] == "red car" and plan["relations"] == []
    assert sum(plan["events"][0]["weights"].values()) == pytest.approx(1.0)


def test_summarize_and_markdown():
    rows = {arm: [row("1", "simple", True), row("2", "temporal", False)] for arm in ec.ARMS}
    s = ec.summarize(rows)
    assert s["ordered"]["simple"]["n"] == 1 and s["ordered"]["simple"]["r1_iou5"][0] == 1.0
    assert s["ordered"]["all"]["n"] == 2 and s["ordered"]["temporal"]["r1_iou5"][0] == 0.0
    text = ec.markdown("t", s, rows)
    assert "| simple | ordered |" in text and "| temporal | frame-only |" in text and "[" in text


def test_arms_include_the_reference_and_main_is_ordered():
    assert ec.MAIN == "ordered" and "whole-video" in ec.ARMS and "frame-only" in ec.ARMS


def test_plot_survives_rates_of_exactly_zero_and_one(tmp_path):
    pytest.importorskip("matplotlib")
    rows = {arm: [row("1", "simple", True), row("2", "temporal", False)] for arm in ec.ARMS}
    assert ec.plot(ec.summarize(rows), "t", tmp_path / "p.png") is True      # used to crash on a -1e-16 error bar
    assert (tmp_path / "p.png").exists()
