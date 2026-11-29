from vsearch import indexing
from vsearch.indexing import settings


def test_config_version_names_fps_and_padding(monkeypatch):
    monkeypatch.setattr(settings, "FIXED_FPS", 1.0)
    monkeypatch.setattr(settings, "PAD_TO_SQUARE", True)
    assert indexing.config_version() == "clip=ViT-B-32/laion2b_s34b_b79k;fps=1;pad=square"
    monkeypatch.setattr(settings, "PAD_TO_SQUARE", False)
    monkeypatch.setattr(settings, "FIXED_FPS", 0.5)
    assert indexing.config_version() == "clip=ViT-B-32/laion2b_s34b_b79k;fps=0.5;pad=crop"


def test_batch_size_does_not_change_config_version(monkeypatch):
    monkeypatch.setattr(settings, "EMBED_BATCH", 4)
    a = indexing.config_version()
    monkeypatch.setattr(settings, "EMBED_BATCH", 64)
    assert indexing.config_version() == a
