"""T5 done-when: the README §5.1 endpoints work against the running stack (Postgres, MinIO, Redis), with httpx.

Opt-in: RUN_E2E_TESTS=1 (needs `docker compose up -d`, migrations, ffmpeg, and loads CLIP + Whisper, ~1 min).
Uploads a generated 12 s video through the API, indexes it with a real worker, then checks status, search,
the cache and the clip URL. The video is deleted afterwards (rows; the MinIO object stays, it is tiny).
"""
import os
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(os.getenv("RUN_E2E_TESTS") != "1", reason="needs the docker stack; RUN_E2E_TESTS=1")


@pytest.fixture(scope="module")
def video_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("e2e") / "e2e_red_then_bars.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=red:size=320x240:rate=10:duration=6",
                    "-f", "lavfi", "-i", "smptebars=size=320x240:rate=10:duration=6",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a",
                    "-t", "12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def test_upload_index_status_search(video_file):
    from vsearch.api import app as api
    from vsearch.common.db import connect
    from vsearch.pipeline import worker

    client = TestClient(api.app)
    assert client.get("/health/ready").json()["postgres"] == "ok"

    with video_file.open("rb") as f:
        r = client.post("/videos", files={"file": (video_file.name, f, "video/mp4")})
    assert r.status_code == 201, r.text
    vid = r.json()["video_id"]
    try:
        st = client.get(f"/videos/{vid}/status").json()
        assert st["status"] == "INDEXING" and st["segments"]["pending"] == st["segments"]["total"] == 1

        worker.run(video_id=vid)                                # index just this video, in-process

        st = client.get(f"/videos/{vid}/status").json()
        assert st["status"] == "READY" and st["progress"] == 1.0

        query = f"a plain solid red screen {vid}"               # unique text: a fresh cache key for this run
        first = client.post("/search", json={"query": query, "top_k": 50}).json()
        mine = [m for m in first["results"] if m["video_id"] == vid]
        assert first["cached"] is False and mine, first
        assert mine[0]["start_sec"] < 6.0                       # the red half comes first
        assert mine[0]["clip_url"].split("#")[1].startswith("t=")

        clip = httpx.get(mine[0]["clip_url"].split("#")[0], headers={"Range": "bytes=0-99"})
        assert clip.status_code in (200, 206) and len(clip.content) > 0

        assert client.post("/search", json={"query": query, "top_k": 50}).json()["cached"] is True
    finally:
        with connect() as conn:
            conn.execute("DELETE FROM videos WHERE video_id = %s", (vid,))
