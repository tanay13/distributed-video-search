"""A2: adaptive frame selection. Pure-function tests on hand-made (time, diff) data, plus checks on real
generated videos through ffmpeg."""
import subprocess

import pytest
from PIL import Image

from vsearch.indexing import settings
from vsearch.indexing.sampling import frame_diffs, sample_frames, select_frames

RULE = dict(threshold=0.10, min_gap=0.25, max_gap=20.0, scene_cut=0.25)


def clock(seconds, fps=4.0):
    return [round(k / fps, 3) for k in range(int(seconds * fps))]


def kept_times(times, diffs, **over):
    return [times[i] for i in select_frames(times, diffs, **{**RULE, **over})]


def test_static_clip_keeps_one_frame_per_max_gap():
    t = clock(60)
    assert kept_times(t, [0.0] * len(t)) == [0.0, 20.0, 40.0]


def test_fast_motion_is_capped_by_min_gap():
    t = clock(5, fps=10)                       # candidates every 0.1 s, every step a big change
    kept = kept_times(t, [0.2] * len(t))
    gaps = [round(b - a, 3) for a, b in zip(kept, kept[1:])]
    assert min(gaps) >= 0.25 and len(kept) == 17       # 0.0, 0.3, 0.6, ... never closer than MIN_GAP


def test_slow_drift_accumulates_and_triggers():
    t = clock(10)
    kept = kept_times(t, [0.01] * len(t))      # each step alone is tiny; 10 steps reach THRESHOLD
    assert kept == [0.0, 2.5, 5.0, 7.5]


def test_scene_cut_kept_immediately():
    t = clock(10)
    d = [0.0] * len(t)
    d[t.index(6.0)] = 0.4
    assert kept_times(t, d) == [0.0, 6.0]


def test_cut_inside_min_gap_waits_for_min_gap():
    t = clock(2, fps=10)
    d = [0.0] * len(t)
    d[1] = 0.5                                  # a cut 0.1 s after the first kept frame
    assert kept_times(t, d) == [0.0, 0.3]       # kept at the first frame allowed (accumulated >= threshold)


def test_same_input_same_output():
    t = clock(30)
    d = [((k * 37) % 11) / 100 for k in range(len(t))]
    assert select_frames(t, d, **RULE) == select_frames(list(t), list(d), **RULE)


def test_global_timestamps_and_edge_cases():
    assert kept_times([100.0, 100.25, 120.0], [0, 0, 0]) == [100.0, 120.0]   # gap measured in global time
    assert select_frames([], [], **RULE) == []
    with pytest.raises(ValueError):
        select_frames([0.0, 1.0], [0.0], **RULE)


def test_frame_diffs(tmp_path):
    paths = []
    for name, color in [("a", 0), ("b", 0), ("c", 255)]:
        p = tmp_path / f"{name}.png"
        Image.new("L", (128, 72), color).save(p)
        paths.append(p)
    assert frame_diffs(paths) == [0.0, 0.0, 1.0]


# ------------------------------------------------------------------ real videos through ffmpeg

def _video(path, source):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", str(path)],
                   check=True)
    return path


@pytest.fixture
def adaptive(monkeypatch):
    for k, v in dict(SAMPLING_MODE="adaptive", ANALYSIS_FPS=4.0, **{k.upper(): v for k, v in RULE.items()}).items():
        monkeypatch.setattr(settings, k, v)


def _sample(path, tmp_path, start, end):
    frames, candidates = sample_frames(str(path), start, end, tmp_path)
    return [t for t, _ in frames], candidates


def test_static_video_is_sampled_sparsely(adaptive, tmp_path):
    video = _video(tmp_path / "static.mp4", "color=c=blue:size=160x90:rate=10:duration=45")
    kept, candidates = _sample(video, tmp_path, 0.0, 45.0)
    assert candidates == 180
    assert kept == [0.0, 20.0, 40.0]


def test_moving_video_is_sampled_densely(adaptive, tmp_path):
    # testsrc2 has a moving pattern on every frame: lots of change -> many more frames than a static shot
    video = _video(tmp_path / "moving.mp4", "testsrc2=size=160x90:rate=10:duration=10")
    kept, candidates = _sample(video, tmp_path, 0.0, 10.0)
    assert candidates == 40
    assert len(kept) > 5
    assert all(b - a >= 0.25 - 1e-9 for a, b in zip(kept, kept[1:]))


def test_fixed_mode_keeps_everything(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "SAMPLING_MODE", "fixed")
    monkeypatch.setattr(settings, "FIXED_FPS", 1.0)
    video = _video(tmp_path / "static.mp4", "color=c=blue:size=160x90:rate=10:duration=5")
    kept, candidates = _sample(video, tmp_path, 0.0, 5.0)
    assert kept == [0.0, 1.0, 2.0, 3.0, 4.0] and candidates == 5
