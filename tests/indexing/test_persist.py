"""A5: config_version on every frame and transcript row, and the ingest-vs-worker config check."""
import numpy as np
import pytest

from vsearch import indexing
from vsearch.common.contracts import FrameRow, SegmentResult, SegmentTask, TranscriptRow
from vsearch.indexing import persist


def task(cfg="ingested-cfg"):
    return SegmentTask("vid", 0, 0.0, 30.0, "raw/vid/original.mp4", 1, cfg)


def result(stats):
    return SegmentResult(frames=[FrameRow("vid", 0, 1.0, np.zeros(512, dtype=np.float32))],
                         transcripts=[TranscriptRow("vid", 0, 1.0, 2.0, "hello")], stats=stats)


def test_rows_carry_the_config_they_were_made_with(fake_conn):
    conn = fake_conn
    persist.save_segment(conn, task(), result({"config_version": "worker-cfg"}))
    frames, transcripts = conn.log[0][2], conn.log[2][2]
    assert frames[0][-1] == "worker-cfg" and transcripts[0][-1] == "worker-cfg"


@pytest.mark.parametrize("cfg, stored", [("ingested-cfg", "ingested-cfg"), ("", None)])   # unknown -> NULL, not ""
def test_falls_back_to_task_config(fake_conn, cfg, stored):
    persist.save_segment(fake_conn, task(cfg=cfg), result({}))
    assert fake_conn.log[0][2][0][-1] == stored


def test_frame_upsert_updates_config_on_conflict():
    assert "config_version = EXCLUDED.config_version" in persist.UPSERT_FRAME_SQL


def test_check_config_accepts_match_and_empty(monkeypatch):
    monkeypatch.setattr(indexing, "config_version", lambda: "cfg-a")
    assert indexing.check_config("cfg-a") == "cfg-a"
    assert indexing.check_config("") == "cfg-a"                 # videos ingested before config_version existed


def test_check_config_rejects_mismatch(monkeypatch):
    monkeypatch.setattr(indexing, "config_version", lambda: "clip=x;fps=1;pad=square;whisper=small")
    with pytest.raises(RuntimeError, match="config mismatch"):
        indexing.check_config("clip=x;fps=2;pad=square;whisper=small")
