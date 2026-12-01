"""HTTP API (T5, README §5.1): a thin layer over the pipeline (upload, status) and search.

Run:  uv run python -m vsearch.api                  # http://localhost:8000, docs at /docs
      uv run uvicorn vsearch.api.app:app --reload   # while developing

    POST /videos                  multipart file upload -> {"video_id": ...}; workers index it afterwards
    GET  /videos/{id}/status      video status + segment counts (total, pending, processing, done, failed)
    POST /search                  {"query": "...", "top_k": 5} -> ranked moments with a clip_url
    GET  /health                  liveness: the process answers
    GET  /health/ready            readiness: Postgres and MinIO reachable (Redis is optional)

Endpoints are plain `def`, so FastAPI runs them in its thread pool: ingest and search block on ffprobe, MinIO,
Postgres and CLIP, and must not block the event loop.
"""
import shutil
import subprocess
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from vsearch.api import cache, public_urls, settings
from vsearch.common import storage
from vsearch.common.db import connect
from vsearch.pipeline.ingest import ingest
from vsearch.search.service import search as run_search


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.PRELOAD_MODEL:
        from vsearch.models import embedder
        embedder.load()          # CLIP text encoder; the first search would otherwise wait for it
    yield


app = FastAPI(title="Distributed Video Search", version="1.0", lifespan=lifespan)


# ------------------------------------------------------------------ models

class UploadOut(BaseModel):
    video_id: str
    filename: str
    status: str = "INDEXING"


class SegmentCounts(BaseModel):
    total: int
    pending: int
    processing: int
    done: int
    failed: int


class StatusOut(BaseModel):
    video_id: str
    filename: str
    status: str                  # UPLOADED | INDEXING | READY | FAILED
    duration_sec: float | None
    segments: SegmentCounts
    progress: float              # done / total, 0..1


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=settings.MAX_TOP_K)


class MomentOut(BaseModel):
    video_id: str
    filename: str
    start_sec: float
    end_sec: float
    score: float
    clip_url: str | None


class SearchOut(BaseModel):
    query: str
    cached: bool
    results: list[MomentOut]


# ------------------------------------------------------------------ endpoints

@app.post("/videos", response_model=UploadOut, status_code=201)
def upload_video(file: UploadFile = File(...)) -> UploadOut:
    filename = Path(file.filename or "upload.mp4").name
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"upload{Path(filename).suffix.lower()}"
        size = 0
        with path.open("wb") as out:                 # stream to disk: videos can be larger than memory
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"file is larger than {settings.MAX_UPLOAD_MB} MB")
                out.write(chunk)
        if size == 0:
            raise HTTPException(400, "empty file")
        try:
            video_id = ingest(str(path), filename)
        except subprocess.CalledProcessError:
            raise HTTPException(400, "ffprobe could not read this file as a video")
        except Exception as e:
            if type(e).__name__ == "QueueFull":        # RabbitMQ is at its limit: back-pressure to the client
                raise HTTPException(503, "the indexing queue is full, try again later",
                                    headers={"Retry-After": "30"})
            raise
    return UploadOut(video_id=video_id, filename=filename)


@app.get("/videos/{video_id}/status", response_model=StatusOut)
def video_status(video_id: uuid.UUID) -> StatusOut:
    with connect() as conn:
        video = conn.execute("SELECT filename, status, duration_sec FROM videos WHERE video_id = %s",
                             (video_id,)).fetchone()
        if video is None:
            raise HTTPException(404, "no such video")
        counts = dict(conn.execute("SELECT status, count(*) FROM segments WHERE video_id = %s GROUP BY status",
                                   (video_id,)).fetchall())
    seg = SegmentCounts(total=sum(counts.values()), pending=counts.get("PENDING", 0),
                        processing=counts.get("PROCESSING", 0), done=counts.get("DONE", 0),
                        failed=counts.get("FAILED", 0))
    return StatusOut(video_id=str(video_id), filename=video[0], status=video[1], duration_sec=video[2],
                     segments=seg, progress=round(seg.done / seg.total, 4) if seg.total else 0.0)


@app.post("/search", response_model=SearchOut)
def search(body: SearchIn) -> SearchOut:
    moments = cache.get(body.query, body.top_k)
    cached = moments is not None
    if not cached:
        try:
            moments = run_search(body.query, body.top_k)
        except Exception as e:
            raise HTTPException(503, f"search is unavailable: {type(e).__name__}")
        cache.put(body.query, body.top_k, moments)
    return SearchOut(query=body.query, cached=cached, results=with_clip_urls(moments))


def with_clip_urls(moments) -> list[MomentOut]:
    """clip_url = presigned URL of the original video + a media fragment, so a browser starts playing at start_sec
    and stops at end_sec (`#t=10.0,38.0`)."""
    ids = list({str(m.video_id) for m in moments})
    keys = {}
    if ids:
        with connect() as conn:
            keys = {str(v): k for v, k in conn.execute(
                "SELECT video_id, object_key FROM videos WHERE video_id = ANY(%s::uuid[])", (ids,)).fetchall()}
    out = []
    for m in moments:
        key = keys.get(str(m.video_id))
        url = (f"{public_urls.presigned_url(key, settings.CLIP_URL_EXPIRES_SEC)}#t={m.start_sec:.1f},{m.end_sec:.1f}"
               if key else None)
        out.append(MomentOut(video_id=str(m.video_id), filename=m.filename, start_sec=m.start_sec,
                             end_sec=m.end_sec, score=round(float(m.score), 4), clip_url=url))
    return out


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/health/ready")
def ready() -> dict:
    checks = {}
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
        checks["postgres"] = "ok"
    except Exception as e:
        checks["postgres"] = f"down: {type(e).__name__}"
    try:
        storage.bucket_exists()
        checks["minio"] = "ok"
    except Exception as e:
        checks["minio"] = f"down: {type(e).__name__}"
    try:
        r = cache.client()
        checks["redis"] = "ok" if r and r.ping() else "disabled"
    except Exception as e:
        checks["redis"] = f"down: {type(e).__name__} (search works without the cache)"
    if checks["postgres"] != "ok" or checks["minio"] != "ok":
        raise HTTPException(503, checks)
    return {"status": "ready", **checks}
