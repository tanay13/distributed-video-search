"""Task message body: which segment to index. JSON for now; T4 switches the encoding to Protocol Buffers.

The message is only a pointer (README §4.1): video_id + segment_id + where the video lives. It never carries video
bytes. `attempt` is NOT in the message: it lives in the segments table and is set when a worker claims the segment.
"""
import json

from vsearch.common.contracts import SegmentTask

CONTENT_TYPE = "application/json"


def encode(task: SegmentTask) -> bytes:
    return json.dumps({"video_id": task.video_id, "segment_id": task.segment_id, "start_sec": task.start_sec,
                       "end_sec": task.end_sec, "object_key": task.object_key,
                       "config_version": task.config_version}).encode()


def decode(body: bytes) -> SegmentTask:
    d = json.loads(body)
    return SegmentTask(d["video_id"], int(d["segment_id"]), float(d["start_sec"]), float(d["end_sec"]),
                       d["object_key"], 0, d.get("config_version", ""))
