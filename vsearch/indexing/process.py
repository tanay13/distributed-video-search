"""Contract: process_segment(task) -> SegmentResult. Frames -> CLIP vectors, audio -> Whisper. Touches no database."""
import shutil
import tempfile
import time
from pathlib import Path

from vsearch.common import storage
from vsearch import indexing
from vsearch.common.contracts import FrameRow, SegmentResult, SegmentTask, TranscriptRow
from vsearch.indexing import settings
from vsearch.indexing.sampling import sample_frames
from vsearch.indexing.scenes import segment_cuts
from vsearch.indexing.transcribe import probe, transcribe_segment
from vsearch.models import embedder


def process_segment(task: SegmentTask) -> SegmentResult:
    """Raises on failure (the worker then marks the segment FAILED)."""
    config = indexing.check_config(task.config_version)       # before any work: a mismatch fails fast
    url = storage.presigned_url(task.object_key)
    with tempfile.TemporaryDirectory() as tmp:
        t0 = time.time()
        frames, candidates = sample_frames(url, task.start_sec, task.end_sec, Path(tmp))
        t1 = time.time()
        if not frames:
            raise RuntimeError("ffmpeg produced no frames")

        if settings.KEEP_FRAMES:  # debug: copy frames out so you can look at them
            dest = Path("debug_frames") / task.video_id / f"seg_{task.segment_id}"
            dest.mkdir(parents=True, exist_ok=True)
            for t, f in frames:
                shutil.copy(f, dest / f"{t:08.2f}s.jpg")

        vectors = embedder.embed_images([f for _, f in frames])   # shape (N, 512)
        t2 = time.time()

        pieces = (transcribe_segment(url, task.start_sec, task.end_sec, Path(tmp))
                  if settings.TRANSCRIBE else [])
        t3 = time.time()

    cuts = segment_cuts(url, task.start_sec, task.end_sec, probe(url)[1]) if settings.SCENES else []
    t4 = time.time()

    rows = [FrameRow(task.video_id, task.segment_id, t, vec) for (t, _), vec in zip(frames, vectors)]
    transcripts = [TranscriptRow(task.video_id, task.segment_id, s, e, text) for s, e, text in pieces]
    return SegmentResult(frames=rows, transcripts=transcripts, scene_cuts=cuts,
                         stats={"config_version": config, "frames": len(rows), "candidates": candidates, "sampling": settings.SAMPLING_MODE,
                                "transcripts": len(transcripts), "ffmpeg_s": round(t1 - t0, 2),
                                "clip_s": round(t2 - t1, 2), "whisper_s": round(t3 - t2, 2),
                                "scene_cuts": len(cuts), "scenes_s": round(t4 - t3, 2)})

