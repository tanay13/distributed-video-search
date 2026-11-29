"""Scene cuts (A4). PySceneDetect's ContentDetector per segment; finalize_video merges them into scenes.

PySceneDetect needs OpenCV, whose bundled ffmpeg libraries clash with PyAV's (loaded by faster-whisper) in one
macOS process ("Class ... is implemented in both ... may cause mysterious crashes"). So detection runs in a
short-lived child process (`python -m vsearch.indexing.scenes URL START END`) and the worker never imports cv2.

Segments overlap, so a cut in an overlap is seen twice. Each cut belongs to the segment whose core contains it,
the same core as for transcripts but with the fixed boundary (overlap middle): unlike whisper's word times, a cut's
time is a frame timestamp from the file, identical for both segments.
"""
import json
import subprocess
import sys

from vsearch.indexing import settings
from vsearch.indexing.transcribe import core_bounds

START_EDGE_SEC = 0.1    # a "cut" right at the segment start is just where decoding began, not a real cut


# ------------------------------------------------------------------ pure rules (unit-tested)

def own_cuts(cuts: list[float], start: float, end: float, overlap: float, duration: float | None) -> list[float]:
    """The cuts this segment is responsible for: inside its core, not at the decode start, sorted, unique."""
    lo, hi = core_bounds(start, end, overlap, duration)
    return sorted({round(c, 3) for c in cuts if lo <= c < hi and c > start + START_EDGE_SEC})


def merge_cuts(cuts: list[float], duration: float, min_scene: float) -> list[float]:
    """All segments' cuts -> the video's cut list: sorted, inside (0, duration), no two closer than min_scene
    (the earlier one wins), and none closer than min_scene to the video's start or end."""
    out: list[float] = []
    for c in sorted(set(cuts)):
        if c < min_scene or c > duration - min_scene:
            continue
        if out and c - out[-1] < min_scene:
            continue
        out.append(c)
    return out


def scene_intervals(cuts: list[float], duration: float) -> list[tuple[int, float, float]]:
    """[(scene_id, start, end)] covering [0, duration]; scene k runs from cut k-1 to cut k."""
    bounds = [0.0, *cuts, duration]
    return [(k, bounds[k], bounds[k + 1]) for k in range(len(bounds) - 1)]


# ------------------------------------------------------------------ detection (child process)

def _detect_here(video_url: str, start: float, end: float, threshold: float) -> list[float]:
    """Runs in the child process only. Global times of the scene starts PySceneDetect finds in [start, end).

    min_scene_len is 1 frame on purpose: PySceneDetect counts it from where decoding began, so a larger value
    would hide cuts just after the segment start that this segment owns. MIN_SCENE_SEC is applied once, for the
    whole video, in merge_cuts."""
    from scenedetect import ContentDetector, SceneManager, open_video

    video = open_video(video_url)
    if start > 0:
        video.seek(start)
    manager = SceneManager()
    manager.add_detector(ContentDetector(threshold=threshold, min_scene_len=1))
    manager.detect_scenes(video, end_time=end)
    return [round(s.seconds, 3) for s, _ in manager.get_scene_list()]


def detect_cuts(video_url: str, start: float, end: float) -> list[float]:
    """Raw cuts in [start, end), global seconds (before own_cuts). Raises if detection fails."""
    out = subprocess.run(
        [sys.executable, "-m", "vsearch.indexing.scenes", video_url, str(start), str(end)],
        capture_output=True, text=True, timeout=settings.SCENE_TIMEOUT_SEC)
    if out.returncode != 0:
        raise RuntimeError(f"scene detection failed: {out.stderr.strip()[-500:]}")
    return json.loads(out.stdout.strip().splitlines()[-1])


def segment_cuts(video_url: str, start: float, end: float, duration: float | None) -> list[float]:
    """The cuts this segment owns, global seconds."""
    return own_cuts(detect_cuts(video_url, start, end), start, end, settings.SEGMENT_OVERLAP_SEC, duration)


if __name__ == "__main__":
    url, a, b = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    print(json.dumps(_detect_here(url, a, b, settings.SCENE_THRESHOLD)))
