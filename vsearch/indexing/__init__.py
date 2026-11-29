"""Indexing (Aditya): frames, CLIP, Whisper, scenes. Called by the pipeline worker through the contracts."""
from vsearch.indexing import settings
from vsearch.models import CLIP_MODEL, CLIP_PRETRAINED


def config_version() -> str:
    """Contract: a string naming every setting that changes what indexing produces. Stored with each
    video at ingest, so results from different settings can be told apart (Experiment B)."""
    pad = "square" if settings.PAD_TO_SQUARE else "crop"
    if settings.SAMPLING_MODE == "adaptive":
        s = settings
        sampling = (f"adaptive(afps={s.ANALYSIS_FPS:g},t={s.THRESHOLD:g},min={s.MIN_GAP:g},"
                    f"max={s.MAX_GAP:g},cut={s.SCENE_CUT:g})")
    else:
        sampling = f"fps={settings.FIXED_FPS:g}"
    whisper = settings.WHISPER_MODEL if settings.TRANSCRIBE else "off"
    scenes = f"content({settings.SCENE_THRESHOLD:g},{settings.MIN_SCENE_SEC:g})" if settings.SCENES else "off"
    return f"clip={CLIP_MODEL}/{CLIP_PRETRAINED};{sampling};pad={pad};whisper={whisper};scenes={scenes}"


def check_config(task_config_version: str) -> str:
    """The config this process indexes with. Raises if the video was ingested with different settings
    (e.g. .env changed between ingest and worker): one video must not mix frames from two configs."""
    mine = config_version()
    if task_config_version and task_config_version != mine:
        raise RuntimeError(f"config mismatch: video was ingested with {task_config_version!r} but this worker "
                           f"indexes with {mine!r}. Fix the worker's settings, or re-ingest the video.")
    return mine
