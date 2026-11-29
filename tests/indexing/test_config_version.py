from vsearch import indexing
import pytest

from vsearch.indexing import settings


@pytest.fixture(autouse=True)
def whisper_small(monkeypatch):
    monkeypatch.setattr(settings, "TRANSCRIBE", True)
    monkeypatch.setattr(settings, "WHISPER_MODEL", "small")


def test_config_version_names_fps_and_padding(monkeypatch):
    monkeypatch.setattr(settings, "SAMPLING_MODE", "fixed")
    monkeypatch.setattr(settings, "FIXED_FPS", 1.0)
    monkeypatch.setattr(settings, "PAD_TO_SQUARE", True)
    assert indexing.config_version() == "clip=ViT-B-32/laion2b_s34b_b79k;fps=1;pad=square;whisper=small"
    monkeypatch.setattr(settings, "PAD_TO_SQUARE", False)
    monkeypatch.setattr(settings, "FIXED_FPS", 0.5)
    assert indexing.config_version() == "clip=ViT-B-32/laion2b_s34b_b79k;fps=0.5;pad=crop;whisper=small"


def test_batch_size_does_not_change_config_version(monkeypatch):
    monkeypatch.setattr(settings, "EMBED_BATCH", 4)
    a = indexing.config_version()
    monkeypatch.setattr(settings, "EMBED_BATCH", 64)
    assert indexing.config_version() == a


def test_adaptive_config_version_names_every_rule_setting(monkeypatch):
    for k, v in dict(SAMPLING_MODE="adaptive", ANALYSIS_FPS=4.0, THRESHOLD=0.1, MIN_GAP=0.25,
                     MAX_GAP=20.0, SCENE_CUT=0.25, PAD_TO_SQUARE=True).items():
        monkeypatch.setattr(settings, k, v)
    assert indexing.config_version() == (
        "clip=ViT-B-32/laion2b_s34b_b79k;adaptive(afps=4,t=0.1,min=0.25,max=20,cut=0.25);pad=square;whisper=small")


def test_transcribe_off_is_recorded(monkeypatch):
    monkeypatch.setattr(settings, "TRANSCRIBE", False)
    assert indexing.config_version().endswith(";whisper=off")
