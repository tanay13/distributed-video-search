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
