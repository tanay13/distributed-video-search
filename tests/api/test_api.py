"""T5 API, without a running stack: ingest, search, Postgres, MinIO and Redis are replaced by fakes."""
import uuid

import pytest
from fastapi.testclient import TestClient

from vsearch.api import app as api
from vsearch.api import cache
from vsearch.common.contracts import Moment

VID = "0e2229f4-2688-4e0d-871e-cccf251ca693"


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeConn:
    """Answers SQL by the first table name it mentions."""

    def __init__(self, tables):
        self.tables, self.sql = tables, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql.append(sql)
        for name, rows in self.tables.items():
            if name in sql:
                return FakeResult(rows)
        return FakeResult([])


class FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, k):
        return self.data.get(k)

    def set(self, k, v, ex=None):
        self.data[k] = v

    def ping(self):
        return True


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(api.settings, "REDIS_URL", "")          # no cache unless a test adds one
    monkeypatch.setattr(api.public_urls, "presigned_url", lambda key, exp=3600: f"http://minio/{key}?sig=x")
    return TestClient(api.app)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_upload_calls_ingest_with_the_original_filename(client, monkeypatch):
    seen = {}

    def fake_ingest(path, filename):
        seen["bytes"] = open(path, "rb").read()
        seen["filename"] = filename
        return VID

    monkeypatch.setattr(api, "ingest", fake_ingest)
    r = client.post("/videos", files={"file": ("lecture 1.mp4", b"fake video bytes", "video/mp4")})
    assert r.status_code == 201
    assert r.json() == {"video_id": VID, "filename": "lecture 1.mp4", "status": "INDEXING"}
    assert seen == {"bytes": b"fake video bytes", "filename": "lecture 1.mp4"}


def test_upload_rejects_empty_and_unreadable_files(client, monkeypatch):
    import subprocess

    def bad_ingest(path, filename):
        raise subprocess.CalledProcessError(1, "ffprobe")

    monkeypatch.setattr(api, "ingest", bad_ingest)
    assert client.post("/videos", files={"file": ("a.mp4", b"", "video/mp4")}).status_code == 400
    r = client.post("/videos", files={"file": ("a.txt", b"not a video", "text/plain")})
    assert r.status_code == 400 and "ffprobe" in r.json()["detail"]


def test_upload_size_limit(client, monkeypatch):
    monkeypatch.setattr(api.settings, "MAX_UPLOAD_MB", 1)
    r = client.post("/videos", files={"file": ("big.mp4", b"x" * (1024 * 1024 + 1), "video/mp4")})
    assert r.status_code == 413


def test_status_counts_segments(client, monkeypatch):
    conn = FakeConn({"FROM videos": [("crash.mp4", "INDEXING", 90.0)],
                     "FROM segments": [("DONE", 2), ("PROCESSING", 1), ("PENDING", 1)]})
    monkeypatch.setattr(api, "connect", lambda: conn)
    r = client.get(f"/videos/{VID}/status").json()
    assert r["status"] == "INDEXING" and r["filename"] == "crash.mp4"
    assert r["segments"] == {"total": 4, "pending": 1, "processing": 1, "done": 2, "failed": 0}
    assert r["progress"] == 0.5


def test_status_unknown_and_malformed_ids(client, monkeypatch):
    monkeypatch.setattr(api, "connect", lambda: FakeConn({}))
    assert client.get(f"/videos/{uuid.uuid4()}/status").status_code == 404
    assert client.get("/videos/not-a-uuid/status").status_code == 422


def test_search_returns_moments_with_clip_urls(client, monkeypatch):
    monkeypatch.setattr(api, "run_search",
                        lambda q, k: [Moment(VID, "crash.mp4", 10.0, 38.0, 0.8312345)])
    monkeypatch.setattr(api, "connect", lambda: FakeConn({"FROM videos": [(VID, "raw/x/original.mp4")]}))
    r = client.post("/search", json={"query": "red car", "top_k": 3}).json()
    assert r["cached"] is False
    assert r["results"] == [{"video_id": VID, "filename": "crash.mp4", "start_sec": 10.0, "end_sec": 38.0,
                             "score": 0.8312, "clip_url": "http://minio/raw/x/original.mp4?sig=x#t=10.0,38.0"}]


def test_search_validates_input(client):
    assert client.post("/search", json={"query": ""}).status_code == 422
    assert client.post("/search", json={"query": "x", "top_k": 0}).status_code == 422
    assert client.post("/search", json={"query": "x", "top_k": 10_000}).status_code == 422


def test_search_cache_hit_skips_search_and_signs_fresh_urls(client, monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache, "_client", fake)
    calls = []
    monkeypatch.setattr(api, "run_search", lambda q, k: calls.append(q) or [Moment(VID, "a.mp4", 1.0, 2.0, 0.5)])
    monkeypatch.setattr(api, "connect", lambda: FakeConn({"FROM videos": [(VID, "raw/a.mp4")]}))
    first = client.post("/search", json={"query": "Red  Car"}).json()
    second = client.post("/search", json={"query": "red car"}).json()     # same query modulo case and spacing
    assert calls == ["Red  Car"]
    assert (first["cached"], second["cached"]) == (False, True)
    assert second["results"] == first["results"]
    assert all('"clip_url": null' in v.decode() if isinstance(v, bytes) else '"clip_url": null' in v
               for v in fake.data.values())                                 # URLs are never cached


def test_search_works_when_redis_is_down(client, monkeypatch):
    class DownRedis:
        def get(self, k):
            raise ConnectionError("redis down")

        def set(self, *a, **kw):
            raise ConnectionError("redis down")

    monkeypatch.setattr(cache, "_client", DownRedis())
    monkeypatch.setattr(api, "run_search", lambda q, k: [])
    r = client.post("/search", json={"query": "anything"})
    assert r.status_code == 200 and r.json()["results"] == []


def test_search_failure_is_a_503(client, monkeypatch):
    def broken(q, k):
        raise RuntimeError("db down")

    monkeypatch.setattr(api, "run_search", broken)
    assert client.post("/search", json={"query": "x"}).status_code == 503


def test_public_urls_are_signed_for_the_public_host(monkeypatch):
    from vsearch.api import public_urls
    monkeypatch.setattr(public_urls, "_client", None)
    monkeypatch.setattr(api.settings, "S3_PUBLIC_ENDPOINT_URL", "http://videos.example:9000")
    url = public_urls.presigned_url("raw/x/original.mp4", 60)
    assert url.startswith("http://videos.example:9000/videos/raw/x/original.mp4?") and "Signature=" in url
