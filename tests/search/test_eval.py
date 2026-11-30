import json
from types import SimpleNamespace

import pytest

from eval import metrics, run_eval

Q = {"id": "q1", "level": "simple", "query": "x", "video": "a.mp4", "start_sec": 10.0, "end_sec": 20.0}


def m(video, s, e):
    return SimpleNamespace(filename=video, start_sec=s, end_sec=e)


def test_iou_basics():
    assert metrics.iou(0, 10, 0, 10) == 1.0
    assert metrics.iou(0, 10, 10, 20) == 0.0
    assert metrics.iou(0, 10, 5, 15) == pytest.approx(5 / 15)
    assert metrics.iou(0, 10, 2, 4) == pytest.approx(0.2)       # contained


def test_other_video_scores_zero():
    assert metrics.result_ious(Q, [m("b.mp4", 10, 20)]) == [0.0]


def test_recall_at_k_uses_any_of_top_k():
    moments = [m("a.mp4", 50, 60), m("b.mp4", 10, 20), m("a.mp4", 10, 19)]    # truth is only at rank 3
    row = metrics.score_query(Q, moments)
    assert not row["recall@1_iou0.5"] and not row["recall@1_iou0.3"]
    assert row["recall@5_iou0.5"] and row["video_hit@1"] is True and row["iou_at_1"] == 0.0


def test_iou_threshold_matters():
    row = metrics.score_query(Q, [m("a.mp4", 10, 14)])           # IoU 0.4
    assert row["recall@1_iou0.3"] and not row["recall@1_iou0.5"]


def test_no_results():
    row = metrics.score_query(Q, [])
    assert row["iou_at_1"] == 0.0 and not row["recall@10_iou0.3"] and not row["video_hit@10"]


def test_split_is_stable_per_video_and_roughly_balanced():
    names = [f"v{i}.mp4" for i in range(2000)]
    splits = [metrics.split_of(n) for n in names]
    assert splits == [metrics.split_of(n) for n in names]
    assert 0.45 < splits.count("val") / len(splits) < 0.55
    assert metrics.split_of("v1.mp4", val_fraction=0.0) == "test"
    assert metrics.split_of("v1.mp4", val_fraction=1.0) == "val"


def test_aggregate_per_level():
    rows = [metrics.score_query(dict(Q, level="simple"), [m("a.mp4", 10, 20)]),
            metrics.score_query(dict(Q, id="q2", level="simple"), []),
            metrics.score_query(dict(Q, id="q3", level="temporal"), [m("a.mp4", 10, 20)])]
    agg = metrics.aggregate(rows)
    assert agg["simple"]["n"] == 2 and agg["simple"]["recall@1_iou0.5"] == 0.5
    assert agg["temporal"]["recall@1_iou0.5"] == 1.0 and agg["all"]["n"] == 3


def test_load_queries_validates(tmp_path):
    good = tmp_path / "g.jsonl"
    good.write_text(json.dumps(Q) + "\n\n", encoding="utf-8")
    assert run_eval.load_queries([good]) == [Q]
    for bad in [dict(Q, level="weird"), {k: v for k, v in Q.items() if k != "video"}, dict(Q, end_sec=5.0)]:
        p = tmp_path / "b.jsonl"
        p.write_text(json.dumps(bad) + "\n", encoding="utf-8")
        with pytest.raises(ValueError):
            run_eval.load_queries([p])
    dup = tmp_path / "d.jsonl"
    dup.write_text(json.dumps(Q) + "\n" + json.dumps(Q) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        run_eval.load_queries([dup])


def test_choose_splits_without_overlap():
    qs = [dict(Q, id=f"q{i}", video=f"v{i}.mp4") for i in range(200)]
    val, test = run_eval.choose(qs, "val"), run_eval.choose(qs, "test")
    assert len(val) + len(test) == 200 and not {q["id"] for q in val} & {q["id"] for q in test}
    assert run_eval.choose(qs, "all") == qs


def test_run_and_table_with_a_fake_search():
    perfect = lambda q, k: [m(q["video"], q["start_sec"], q["end_sec"])]
    nothing = lambda q, k: []
    qs = [Q, dict(Q, id="q2", level="temporal")]
    table = run_eval.format_table({"ordered": metrics.aggregate(run_eval.run(qs, perfect)),
                                   "frame-only": metrics.aggregate(run_eval.run(qs, nothing))})
    assert "ordered" in table and "frame-only" in table and "temporal" in table
    assert run_eval.run(qs, perfect)[0]["recall@1_iou0.5"] is True


def test_video_given_passes_the_right_file_name_to_search():
    seen = []

    def fake(q, k, only_video=None):
        seen.append(only_video)
        return []

    qs = [Q, dict(Q, id="q2", video="b.mp4")]
    run_eval.run(qs, fake, video_given=True)
    assert seen == ["a.mp4", "b.mp4"]
    seen.clear()
    run_eval.run(qs, fake, video_given=False)
    assert seen == [None, None]


def test_mean_weights_averages_plan_events_and_has_a_default():
    plan = {"events": [{"id": 1, "description": "a", "weights": {"visual": 0.2, "speech": 0.8}},
                       {"id": 2, "description": "b", "weights": {"visual": 0.4, "speech": 0.6}}], "relations": []}
    w = run_eval.mean_weights(plan)
    assert w["visual"] == pytest.approx(0.3) and w["speech"] == pytest.approx(0.7)
    d = run_eval.mean_weights(None)
    assert d["visual"] + d["speech"] == pytest.approx(1.0)


def test_three_modes_exist_and_table_lists_them():
    assert set(run_eval.MODES) == {"frame-only", "single-event", "ordered", "whole-video"}
    table = run_eval.format_table({m: metrics.aggregate(run_eval.run([Q], lambda q, k: [])) for m in run_eval.MODES})
    assert all(m in table for m in run_eval.MODES)
