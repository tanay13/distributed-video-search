"""A4: scenes. Pure rules; PySceneDetect on generated videos with known cuts; save_segment; and finalize_video
on a real Postgres (opt-in: RUN_DB_TESTS=1, runs in a transaction that is rolled back)."""
import math
import os
import subprocess
import sys
import uuid

import numpy as np
import pytest

from vsearch.common.contracts import FrameRow, SegmentResult, SegmentTask
from vsearch.indexing import persist, scenes
from vsearch.indexing.scenes import merge_cuts, own_cuts, scene_intervals


# ------------------------------------------------------------------ pure rules

def test_each_cut_in_an_overlap_is_owned_once():
    # segments (0,30) (28,58) (56,70), overlap 2: cores (-inf,29) [29,57) [57,inf)
    seen0 = [10.0, 28.5, 29.5]          # segment 0 decodes 0..30
    seen1 = [28.5, 29.5, 40.0, 56.5]    # segment 1 decodes 28..58
    seen2 = [56.5, 65.0]                # segment 2 decodes 56..70
    owned = own_cuts(seen0, 0, 30, 2, 70) + own_cuts(seen1, 28, 58, 2, 70) + own_cuts(seen2, 56, 70, 2, 70)
    assert owned == [10.0, 28.5, 29.5, 40.0, 56.5, 65.0]


def test_decode_start_is_not_a_cut():
    assert own_cuts([28.0, 28.04, 40.0], 28, 58, 2, 70) == [40.0]       # 28.0 is where decoding began
    assert own_cuts([0.0, 5.0], 0, 30, 2, 70) == [5.0]


def test_merge_cuts_min_scene_and_edges():
    assert merge_cuts([5.0, 5.4, 12.0, 0.3, 69.6, 12.0], duration=70, min_scene=1.0) == [5.0, 12.0]
    assert merge_cuts([], 70, 1.0) == []


def test_scene_intervals_cover_the_video():
    assert scene_intervals([5.0, 12.0], 70) == [(0, 0.0, 5.0), (1, 5.0, 12.0), (2, 12.0, 70)]
    assert scene_intervals([], 70) == [(0, 0.0, 70)]


# ------------------------------------------------------------------ persistence

def test_save_segment_replaces_this_segments_cuts(fake_conn):
    task = SegmentTask("vid", 2, 56.0, 70.0, "k", 1, "cfg")
    persist.save_segment(fake_conn, task, SegmentResult([], [], {}, scene_cuts=[60.0, 65.5]))
    assert fake_conn.log[-2] == ("execute", "DELETE", ("vid", 2))
    assert fake_conn.log[-1] == ("executemany", "INSERT", [("vid", 2, 60.0), ("vid", 2, 65.5)])


# ------------------------------------------------------------------ PySceneDetect on generated videos

def _shots(path, colors, shot_sec):
    """A video made of solid-colour + test-pattern shots, so every cut is a strong, known one."""
    inputs, n = [], len(colors)
    for c in colors:
        src = "testsrc2=" if c == "pattern" else f"color=c={c}:"
        inputs += ["-f", "lavfi", "-i", f"{src}size=320x180:rate=25:duration={shot_sec}"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
                    "".join(f"[{i}]" for i in range(n)) + f"concat=n={n}:v=1[v]", "-map", "[v]",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return [round(shot_sec * k, 3) for k in range(1, n)]


def test_detects_known_cuts_with_global_times(tmp_path):
    truth = _shots(tmp_path / "v.mp4", ["red", "pattern", "black", "white", "pattern"], 3)   # cuts 3, 6, 9, 12
    assert truth == [3.0, 6.0, 9.0, 12.0]
    assert scenes.detect_cuts(str(tmp_path / "v.mp4"), 0.0, 15.0)[1:] == truth          # [0] = decode start
    assert [c for c in scenes.detect_cuts(str(tmp_path / "v.mp4"), 5.0, 15.0) if c > 5.1] == [6.0, 9.0, 12.0]


def test_worker_process_never_imports_opencv(tmp_path):
    _shots(tmp_path / "v.mp4", ["red", "pattern"], 2)
    code = ("import sys; from vsearch.indexing import scenes; scenes.segment_cuts(sys.argv[1], 0, 4, 4.0); "
            "print('cv2' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "v.mp4")], capture_output=True, text=True,
                         check=True).stdout
    assert out.strip() == "False"


def test_detection_failure_raises(tmp_path):
    with pytest.raises(RuntimeError, match="scene detection failed"):
        scenes.detect_cuts(str(tmp_path / "missing.mp4"), 0.0, 5.0)


# ------------------------------------------------------------------ finalize_video on Postgres (opt-in)

@pytest.mark.skipif(os.getenv("RUN_DB_TESTS") != "1", reason="needs the docker Postgres; set RUN_DB_TESTS=1")
def test_finalize_video_builds_scenes_and_is_idempotent():
    from vsearch.common.db import connect
    from vsearch.indexing.finalize import finalize_video

    vid = str(uuid.uuid4())
    rng = np.random.default_rng(0)
    with connect() as conn:
        try:
            conn.execute("INSERT INTO videos (video_id, object_key, filename, duration_sec, status, config_version) "
                         "VALUES (%s, %s, 'test.mp4', 70, 'INDEXING', 'cfg')", (vid, f"test/{vid}"))
            for seg, (s, e) in enumerate([(0, 30), (28, 58), (56, 70)]):
                conn.execute("INSERT INTO segments (video_id, segment_id, start_sec, end_sec) VALUES (%s,%s,%s,%s)",
                             (vid, seg, s, e))
            frames = []
            for seg, (s, e) in enumerate([(0, 30), (28, 58), (56, 70)]):
                for t in range(s, e):
                    v = rng.normal(size=512).astype(np.float32)
                    frames.append(FrameRow(vid, seg, float(t), v / np.linalg.norm(v)))
            cuts = {0: [10.0, 28.5], 1: [40.0, 40.4], 2: [69.5]}       # 40.4 too close, 69.5 too near the end
            for seg, (s, e) in enumerate([(0, 30), (28, 58), (56, 70)]):
                task = SegmentTask(vid, seg, s, e, f"test/{vid}", 1, "cfg")
                persist.save_segment(conn, task, SegmentResult([f for f in frames if f.segment_id == seg], [],
                                                               {"config_version": "cfg"}, scene_cuts=cuts[seg]))

            def snapshot():
                sc = conn.execute("SELECT scene_id, start_sec, end_sec, frame_count, embedding::text, config_version "
                                  "FROM scenes WHERE video_id = %s ORDER BY scene_id", (vid,)).fetchall()
                fr = conn.execute("SELECT segment_id, timestamp_sec, scene_id FROM frames WHERE video_id = %s "
                                  "ORDER BY 1, 2", (vid,)).fetchall()
                return sc, fr

            finalize_video(conn, vid)
            first = snapshot()
            finalize_video(conn, vid)
            assert snapshot() == first                                   # idempotent

            sc, fr = first
            assert [(r[0], r[1], r[2]) for r in sc] == [(0, 0, 10), (1, 10, 28.5), (2, 28.5, 40), (3, 40, 70)]
            assert all(r[5] == "cfg" for r in sc)
            assert dict(((s, t), k) for s, t, k in fr)[(0, 9.0)] == 0
            assert dict(((s, t), k) for s, t, k in fr)[(0, 10.0)] == 1    # a frame at the cut starts the new scene
            assert dict(((s, t), k) for s, t, k in fr)[(1, 29.0)] == 2
            norm = conn.execute("SELECT vector_norm(embedding) FROM scenes WHERE video_id = %s", (vid,)).fetchall()
            assert all(math.isclose(n, 1.0, rel_tol=1e-4) for (n,) in norm)
            # scene 1 = frames 10..28 of segment 0 (+ 28 of segment 1): its count must match
            assert sc[1][3] == sum(1 for s, t, k in fr if k == 1)
        finally:
            conn.rollback()
