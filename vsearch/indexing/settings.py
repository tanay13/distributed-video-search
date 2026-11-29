"""Indexing settings (Aditya). Values come from env vars / .env."""
import os

from dotenv import load_dotenv

load_dotenv()

FIXED_FPS = float(os.getenv("FIXED_FPS", "1"))            # frames sampled per second
KEEP_FRAMES = os.getenv("KEEP_FRAMES", "0") == "1"        # debug: copy frames to ./debug_frames/

# Letterbox frames to a square before CLIP instead of center-cropping (which hides the edges of wide frames).
# Changes the embeddings, so it is part of config_version().
PAD_TO_SQUARE = os.getenv("PAD_TO_SQUARE", "true").lower() in ("1", "true", "yes")
# Frames per CLIP forward pass. Bounds memory; doesn't change the result, so not in config_version().
EMBED_BATCH = int(os.getenv("EMBED_BATCH", "32"))

# Frame selection (README §4.2). fixed = FIXED_FPS frames per second. adaptive = decode candidates at
# ANALYSIS_FPS and keep only the frames where the picture changed (see indexing/sampling.py).
SAMPLING_MODE = os.getenv("SAMPLING_MODE", "fixed").lower()
if SAMPLING_MODE not in ("fixed", "adaptive"):
    raise ValueError(f"SAMPLING_MODE must be fixed or adaptive, got {SAMPLING_MODE!r}")
ANALYSIS_FPS = float(os.getenv("ANALYSIS_FPS", "4"))      # candidate frames per second (1 / MIN_GAP)
THRESHOLD = float(os.getenv("THRESHOLD", "0.10"))         # accumulated mean pixel change that triggers a keep
MIN_GAP = float(os.getenv("MIN_GAP", "0.25"))             # seconds; never keep two frames closer than this
MAX_GAP = float(os.getenv("MAX_GAP", "20"))               # seconds; keep at least one frame this often
SCENE_CUT = float(os.getenv("SCENE_CUT", "0.25"))         # single-step change that counts as a hard cut

# Speech (A3): faster-whisper on each segment's audio. TRANSCRIBE=false skips it (vision-only, faster dev runs).
TRANSCRIBE = os.getenv("TRANSCRIBE", "true").lower() in ("1", "true", "yes")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "auto")        # auto = cuda if available, else cpu
WHISPER_COMPUTE = os.getenv("WHISPER_COMPUTE", "auto")      # auto = float16 on cuda, int8 on cpu
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE") or None    # e.g. "en"; unset = detect per segment
WHISPER_VAD = os.getenv("WHISPER_VAD", "true").lower() in ("1", "true", "yes")   # skip silence (fewer hallucinations)
# Overlap between neighbouring segments. Owned by the pipeline (same env var as pipeline/settings.py); read
# here directly so indexing doesn't import pipeline code. Used to give each word to exactly one segment.
SEGMENT_OVERLAP_SEC = float(os.getenv("SEGMENT_OVERLAP_SEC", "2"))

# Scenes (A4): PySceneDetect ContentDetector per segment, merged across segments by finalize_video.
SCENES = os.getenv("SCENES", "true").lower() in ("1", "true", "yes")
SCENE_THRESHOLD = float(os.getenv("SCENE_THRESHOLD", "27"))     # ContentDetector default; lower = more cuts
MIN_SCENE_SEC = float(os.getenv("MIN_SCENE_SEC", "1.0"))        # no scene shorter than this
SCENE_TIMEOUT_SEC = float(os.getenv("SCENE_TIMEOUT_SEC", "300"))  # per segment (detection runs in a child process)
