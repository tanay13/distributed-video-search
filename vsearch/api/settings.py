"""API settings (Tanay). Values come from env vars / .env."""
import os

from dotenv import load_dotenv

load_dotenv()

# Redis (docker compose publishes it on localhost:6379). Empty = no cache, search still works.
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
SEARCH_CACHE_SEC = int(os.getenv("SEARCH_CACHE_SEC", "60"))     # short: a newly READY video should show up soon
# The MinIO / S3 address a user's BROWSER can reach, for clip URLs. Empty = same as S3_ENDPOINT_URL (local runs).
# Inside docker compose the API talks to http://minio:9000, but browsers need http://localhost:9000.
S3_PUBLIC_ENDPOINT_URL = os.getenv("S3_PUBLIC_ENDPOINT_URL", "")
CLIP_URL_EXPIRES_SEC =int(os.getenv("CLIP_URL_EXPIRES_SEC", "3600"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "2048"))
MAX_TOP_K = int(os.getenv("MAX_TOP_K", "50"))
# Load CLIP when the server starts, so the first search doesn't pay for it. Tests turn it off.
PRELOAD_MODEL = os.getenv("PRELOAD_MODEL", "true").lower() in ("1", "true", "yes")
