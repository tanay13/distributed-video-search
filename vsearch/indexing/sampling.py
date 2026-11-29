"""Adaptive frame selection (README §4.2). Keep a frame when the picture has changed enough, not on a fixed clock.

Three parts:
- `sample_frames`: what process_segment calls. Applies SAMPLING_MODE (fixed | adaptive).
- `select_frames`: the rule itself, a pure function over (timestamp, diff) numbers. No I/O, so it is easy
  to unit-test and fully deterministic: the same input always gives the same frames.
- `frame_diffs`: turns image files into those numbers (downscaled grayscale, mean absolute pixel difference).
"""
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PIL import Image

from vsearch.indexing import settings
from vsearch.indexing.frames import extract_frames

DIFF_SIZE = (64, 36)   # compare tiny grayscale thumbnails: cheap, and ignores pixel-level noise
EPS = 1e-9             # float tolerance: 0.25 s steps or ten 0.01 diffs must not just miss a limit by rounding


def select_frames(times: Sequence[float], diffs: Sequence[float], *, threshold: float, min_gap: float,
                  max_gap: float, scene_cut: float) -> list[int]:
    """Return the indices of the frames to keep.

    times[i]  global timestamp of candidate frame i (increasing)
    diffs[i]  change between frame i-1 and frame i, in [0, 1] (diffs[0] is ignored)

    The first frame is always kept. After that, frame i is kept when at least `min_gap` seconds have passed
    since the last kept frame AND one of these holds:
      - diffs[i] >= scene_cut          (a hard cut to a new shot)
      - change accumulated since the last kept frame >= threshold   (slow drift adds up)
      - gap >= max_gap                 (a static shot still gets one frame every max_gap)
    """
    if len(times) != len(diffs):
        raise ValueError(f"times ({len(times)}) and diffs ({len(diffs)}) differ in length")
    if not times:
        return []
    kept = [0]
    last_t = times[0]
    accumulated = 0.0
    for i in range(1, len(times)):
        accumulated += diffs[i]
        gap = times[i] - last_t
        if gap < min_gap - EPS:
            continue
        if diffs[i] >= scene_cut - EPS or accumulated >= threshold - EPS or gap >= max_gap - EPS:
            kept.append(i)
            last_t = times[i]
            accumulated = 0.0
    return kept


def frame_diffs(paths: Sequence[Path]) -> list[float]:
    """Mean absolute difference between consecutive frames, each as a small grayscale thumbnail, in [0, 1].
    diffs[0] = 0.0 (there is no previous frame)."""
    diffs: list[float] = []
    prev = None
    for p in paths:
        with Image.open(p) as im:
            cur = np.asarray(im.convert("L").resize(DIFF_SIZE, Image.BILINEAR), dtype=np.float32) / 255.0
        diffs.append(0.0 if prev is None else float(np.abs(cur - prev).mean()))
        prev = cur
    return diffs


def sample_frames(video_url: str, start: float, end: float, out_dir: Path) -> tuple[list[tuple[float, Path]], int]:
    """Frames of [start, end) to embed, as [(global_timestamp_sec, file)], plus the number of candidates.

    fixed:    every frame at FIXED_FPS (candidates == kept).
    adaptive: candidates at ANALYSIS_FPS, then `select_frames` keeps the ones where the picture changed.
    """
    if settings.SAMPLING_MODE != "adaptive":
        frames = extract_frames(video_url, start, end, out_dir, settings.FIXED_FPS)
        return frames, len(frames)
    candidates = extract_frames(video_url, start, end, out_dir, settings.ANALYSIS_FPS)
    keep = select_frames([t for t, _ in candidates], frame_diffs([f for _, f in candidates]),
                         threshold=settings.THRESHOLD, min_gap=settings.MIN_GAP,
                         max_gap=settings.MAX_GAP, scene_cut=settings.SCENE_CUT)
    return [candidates[i] for i in keep], len(candidates)
