"""Make pipeline tests importable on a fresh clone without a .env.

vsearch/common/config.py reads POSTGRES_USER etc. with os.environ[...] at import time. Load the real .env first
(so DB tests use the real credentials), then fill in harmless placeholders for anything still missing.
"""
import os

from dotenv import load_dotenv

load_dotenv()
for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD"):
    os.environ.setdefault(key, "test")
