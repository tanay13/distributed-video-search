"""Search tests must not need Postgres, MinIO or CLIP. Give the shared config dummy env vars and
replace the heavy CLIP embedder module with an empty stand-in before anything imports it."""
import os
import sys
import types

for key, val in {"POSTGRES_USER": "t", "POSTGRES_PASSWORD": "t", "POSTGRES_DB": "t",
                 "MINIO_ROOT_USER": "t", "MINIO_ROOT_PASSWORD": "t"}.items():
    os.environ.setdefault(key, val)

if "vsearch.models.embedder" not in sys.modules:
    try:
        import vsearch.models.embedder  # noqa: F401  (use the real one if its dependencies are installed)
    except Exception:
        fake = types.ModuleType("vsearch.models.embedder")
        fake.embed_text = lambda q: None
        sys.modules["vsearch.models.embedder"] = fake
        import vsearch.models
        vsearch.models.embedder = fake


import pytest


@pytest.fixture(autouse=True)
def no_real_planner(monkeypatch):
    """Tests never call the Claude API: the planner returns the one-event fallback unless a test sets its own."""
    from vsearch.search import planner
    monkeypatch.setattr(planner, "plan_query", planner.default_plan)
