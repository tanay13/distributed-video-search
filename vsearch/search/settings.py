"""Search settings (Darshil). Values come from env vars / .env."""
import os

from dotenv import load_dotenv

load_dotenv()

CANDIDATE_FRAMES = int(os.getenv("CANDIDATE_FRAMES", "50"))   # nearest frames to fetch before grouping
SCORE_MARGIN = float(os.getenv("SCORE_MARGIN", "0.05"))       # keep frames within this much of the best
MERGE_GAP_SEC = float(os.getenv("MERGE_GAP_SEC", "2.0"))      # hits this close (same video) = one moment
# A frame sampled at t stands for the video until the next sample: t .. t + 1/fps.
# Reads the same FIXED_FPS env var indexing uses, without importing indexing code.
FRAME_LEN_SEC = 1 / float(os.getenv("FIXED_FPS", "1"))

# --- temporal reranker (D5)
RERANK_LAMBDA = float(os.getenv("RERANK_LAMBDA", "0.01"))    # penalty per second of gap between events
RERANK_PAD_SEC = float(os.getenv("RERANK_PAD_SEC", "1.0"))   # context added before the first and after the last event

# --- speech retrieval + fusion
CANDIDATE_TRANSCRIPTS = int(os.getenv("CANDIDATE_TRANSCRIPTS", "50"))   # transcript pieces to fetch
W_VISUAL = float(os.getenv("W_VISUAL", "0.8"))      # default modality weights for a plain query
W_SPEECH = float(os.getenv("W_SPEECH", "0.2"))

# --- timeline
TIMELINE_JOIN_SEC = float(os.getenv("TIMELINE_JOIN_SEC", "0.5"))          # speech pieces this close across a segment boundary = one
TIMELINE_VISUAL_GAP_SEC = float(os.getenv("TIMELINE_VISUAL_GAP_SEC", "10.0"))  # frames this close = one visual interval

# --- query planner
# Key comes from the environment (ANTHROPIC_API_KEY in .env), never from code.
PLANNER_MODEL = os.getenv("PLANNER_MODEL", "claude-opus-5-5")     # any Claude model id; cheaper ones also work
PLANNER_EFFORT = os.getenv("PLANNER_EFFORT", "low")               # planning is a small extraction task
PLANNER_TIMEOUT_SEC = float(os.getenv("PLANNER_TIMEOUT_SEC", "15"))
PLANNER_MAX_EVENTS = int(os.getenv("PLANNER_MAX_EVENTS", "4"))
PLANNER_CACHE_SIZE = int(os.getenv("PLANNER_CACHE_SIZE", "256"))   # plans kept in memory, keyed by query hash

# --- integration (service.search)
# If the best and worst candidate frame scores differ by less than this, the picture says nothing about the
# query (e.g. a lecture of near-identical slides), so speech matches alone decide where the moment is.
FLAT_VISUAL_SPREAD = float(os.getenv("FLAT_VISUAL_SPREAD", str(SCORE_MARGIN)))
RERANK_CANDIDATES_PER_EVENT = int(os.getenv("RERANK_CANDIDATES_PER_EVENT", "100"))   # best hits kept per event

# --- coarse-to-fine retrieval
COARSE_TO_FINE = os.getenv("COARSE_TO_FINE", "true").lower() in ("1", "true", "yes")   # false = search every frame
CANDIDATE_SCENES = int(os.getenv("CANDIDATE_SCENES", "10"))                            # scenes kept in the coarse step

# --- speech windows (migration 302)
SPEECH_WINDOWS = os.getenv("SPEECH_WINDOWS", "true").lower() in ("1", "true", "yes")   # false = rank single transcript pieces
SPEECH_WINDOW_SEC = float(os.getenv("SPEECH_WINDOW_SEC", "20"))                        # window length
SPEECH_WINDOW_STRIDE_SEC = float(os.getenv("SPEECH_WINDOW_STRIDE_SEC", "10"))          # a new window every this many seconds
