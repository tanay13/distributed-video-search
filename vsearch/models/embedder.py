"""CLIP wrapper. The ONLY code that runs the model (the model id lives in vsearch/models/__init__.py).

Both indexing (images) and search (text) go through this file, so they are guaranteed to use
the same model. Vectors from two different models live in different spaces and can't be compared.
"""
import time

import numpy as np
import open_clip
import torch
from PIL import Image

from vsearch.indexing import settings
from vsearch.models import CLIP_MODEL as MODEL_NAME
from vsearch.models import CLIP_PRETRAINED as PRETRAINED
from vsearch.models import EMBED_DIM
from vsearch.models.image import pad_to_square as _pad

DEVICE = ("mps" if torch.backends.mps.is_available()       # Apple GPU
          else "cuda" if torch.cuda.is_available()          # NVIDIA GPU (the T4 in the cloud)
          else "cpu")

_model = _preprocess = _tokenizer = None


def load() -> None:
    """Load the model once per process. Takes a few seconds; the first run also downloads ~600 MB."""
    global _model, _preprocess, _tokenizer
    if _model is not None:
        return
    t0 = time.time()
    model, _, preprocess = open_clip.create_model_and_transforms(MODEL_NAME, pretrained=PRETRAINED)
    _model = model.to(DEVICE).eval()          # eval() = inference mode
    _preprocess = preprocess                  # resize -> center-crop 224x224 -> normalize colors
    _tokenizer = open_clip.get_tokenizer(MODEL_NAME)
    print(f"[embedder] loaded {MODEL_NAME}/{PRETRAINED} on {DEVICE} in {time.time() - t0:.1f}s", flush=True)


def _normalize(x: torch.Tensor) -> np.ndarray:
    """Scale each vector to length 1, so cosine similarity only compares direction (= meaning)."""
    x = x / x.norm(dim=-1, keepdim=True)
    return x.float().cpu().numpy()


@torch.no_grad()  # we're not training: skip the gradient bookkeeping (faster, less memory)
def embed_images(paths: list, *, pad_to_square: bool | None = None, batch_size: int | None = None) -> np.ndarray:
    """N image files -> array of shape (N, 512), normalized float32.

    pad_to_square / batch_size default to indexing settings PAD_TO_SQUARE / EMBED_BATCH. Images are opened
    one chunk at a time, so memory stays bounded however many frames a segment has.
    """
    load()
    pad = settings.PAD_TO_SQUARE if pad_to_square is None else pad_to_square
    size = batch_size or settings.EMBED_BATCH
    if not paths:
        return np.zeros((0, EMBED_DIM), dtype=np.float32)
    out = []
    for i in range(0, len(paths), size):
        images = [Image.open(p).convert("RGB") for p in paths[i:i + size]]
        if pad:
            images = [_pad(im) for im in images]
        batch = torch.stack([_preprocess(im) for im in images]).to(DEVICE)
        out.append(_normalize(_model.encode_image(batch)))
    return np.concatenate(out)


@torch.no_grad()
def embed_text(text: str) -> np.ndarray:
    """One sentence -> array of shape (512,). Used by search."""
    load()
    tokens = _tokenizer([text]).to(DEVICE)
    return _normalize(_model.encode_text(tokens))[0]
