"""API tests import vsearch.api.app, which imports config (needs DB env vars) and would load CLIP at startup."""
import os

from dotenv import load_dotenv

load_dotenv()
for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD"):
    os.environ.setdefault(key, "test")
os.environ.setdefault("PRELOAD_MODEL", "false")
