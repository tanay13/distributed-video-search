"""Search result cache in Redis: `cache:search:{hash}` -> JSON list of moments, with a short TTL (README §5.5).

The cache is an optimisation only. If Redis is not configured or not reachable, every call is a miss and search
runs normally. Cached moments have NO clip_url: presigned URLs expire, so the API signs fresh ones per response.
"""
import hashlib
import json
from dataclasses import asdict

from vsearch.api import settings
from vsearch.common.contracts import Moment

_client = None


def client():
    """The Redis client, or None when REDIS_URL is empty. Created lazily so importing this needs no Redis."""
    global _client
    if _client is None and settings.REDIS_URL:
        import redis
        _client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
    return _client


def key(query: str, top_k: int) -> str:
    """Same query modulo case and spacing = same key."""
    norm = " ".join(query.lower().split())
    return "cache:search:" + hashlib.sha256(f"{top_k}|{norm}".encode()).hexdigest()


def get(query: str, top_k: int) -> list[Moment] | None:
    try:
        r = client()
        raw = r.get(key(query, top_k)) if r else None
    except Exception:          # Redis down: behave like a miss
        return None
    if raw is None:
        return None
    return [Moment(**m) for m in json.loads(raw)]


def put(query: str, top_k: int, moments: list[Moment]) -> None:
    try:
        r = client()
        if r:
            data = [{**asdict(m), "clip_url": None, "video_id": str(m.video_id)} for m in moments]
            r.set(key(query, top_k), json.dumps(data), ex=settings.SEARCH_CACHE_SEC)
    except Exception:
        pass
