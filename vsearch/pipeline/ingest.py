"""Register a local video so workers can index it.

Run:  uv run python -m vsearch.pipeline.ingest path/to/video.mp4

What it does (this is what POST /videos will do later):
  1. get the video duration with ffprobe
  2. upload the file to MinIO at raw/{video_id}/original.mp4
  3. insert one row in `videos` and N PENDING rows in `segments`
  4. with QUEUE_BACKEND=rabbitmq: publish one message per segment (T2)
Workers then pick up the segments (vsearch.pipeline.worker).
"""
import json
import subprocess
import sys
import uuid
from pathlib import Path

from vsearch import indexing
from vsearch.common import storage
from vsearch.common.contracts import SegmentTask
from vsearch.common.config import settings
from vsearch.common.db import connect
from vsearch.pipeline import settings as pipeline_settings


def probe_duration(path: str) -> float:
    """Ask ffprobe for the container duration in seconds."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        capture_output=True, text=True, check=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def make_segments(duration: float, seg_len: float, overlap: float) -> list[tuple[float, float]]:
    """Split [0, duration] into windows of seg_len that overlap by `overlap` seconds.

    Example (duration=70, seg_len=30, overlap=2):  (0,30) (28,58) (56,70)
    The overlap means an event right at a cut is fully inside at least one segment.
    """
    step = seg_len - overlap
    segments, start = [], 0.0
    while True:
        end = min(start + seg_len, duration)
        segments.append((round(start, 3), round(end, 3)))
        if end >= duration:
            return segments
        start += step


def ingest(path: str, filename: str | None = None) -> str:
    """Register the video at `path`. `filename` is the name users see (the API passes the uploaded file's name,
    since `path` is then a temp file); default: the name of `path`."""
    video_id = str(uuid.uuid4())
    filename = filename or Path(path).name
    object_key = f"raw/{video_id}/original{Path(filename).suffix.lower() or '.mp4'}"

    duration = probe_duration(path)
    segments = make_segments(duration, pipeline_settings.SEGMENT_SEC, pipeline_settings.SEGMENT_OVERLAP_SEC)
    config_version = indexing.config_version()   # which indexing settings this video is indexed with

    storage.upload_file(path, object_key)
    print(f"Uploaded {filename} ({duration:.1f}s) -> s3://{settings.s3_bucket}/{object_key}")

    # One transaction: either the video and all its segments exist, or none do.
    with connect() as conn:
        conn.execute(
            "INSERT INTO videos (video_id, object_key, filename, duration_sec, status, config_version) "
            "VALUES (%s, %s, %s, %s, 'INDEXING', %s)",
            (video_id, object_key, filename, duration, config_version),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO segments (video_id, segment_id, start_sec, end_sec) VALUES (%s, %s, %s, %s)",
                [(video_id, i, s, e) for i, (s, e) in enumerate(segments)],
            )

    if pipeline_settings.QUEUE_BACKEND == "rabbitmq":
        publish_or_undo(video_id, [SegmentTask(video_id, i, s, e, object_key, 0, config_version)
                                   for i, (s, e) in enumerate(segments)])

    print(f"video_id={video_id}  segments={len(segments)}  config_version={config_version}")
    for i, (s, e) in enumerate(segments):
        print(f"  segment {i}: {s:7.2f}s -> {e:7.2f}s  PENDING")
    return video_id


def publish_or_undo(video_id: str, tasks: list[SegmentTask]) -> None:
    """Publish the segments' messages AFTER the rows are committed (a worker that gets a message must find its row).
    If RabbitMQ refuses them (queue full), delete the video again and re-raise: the upload is rejected as a whole.
    Messages already published for it then name a missing segment, and workers drop them."""
    from vsearch.pipeline.queue import rabbitmq
    try:
        rabbitmq.publish(tasks)
    except Exception:
        with connect() as conn:
            conn.execute("DELETE FROM videos WHERE video_id = %s", (video_id,))
        raise


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m vsearch.pipeline.ingest <video_file>")
    ingest(sys.argv[1])
