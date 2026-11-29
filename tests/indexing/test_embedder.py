"""embed_images batching + padding, with a fake model (no weights download). The real-model test that an
object at the frame edge is only found with padding is opt-in: RUN_CLIP_TESTS=1 (downloads ~600 MB once)."""
import os

import numpy as np
import pytest
import torch
from PIL import Image, ImageDraw

from vsearch.models import embedder


class FakeModel:
    """Each image's vector = [mean red, mean green, width-marker, 1, 0...], so we can check order and padding."""
    def __init__(self):
        self.batch_sizes = []

    def encode_image(self, batch):
        self.batch_sizes.append(batch.shape[0])
        v = torch.zeros(batch.shape[0], 512)
        v[:, 0] = batch[:, 0].mean(dim=(1, 2))
        v[:, 1] = batch[:, 1].mean(dim=(1, 2))
        v[:, 2] = 1.0
        return v


def fake_preprocess(img):
    """Like CLIP's: squash to 8x8 after a center crop (the crop is what hides frame edges)."""
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s)).resize((8, 8))
    return torch.from_numpy(np.asarray(img, dtype=np.float32) / 255).permute(2, 0, 1)


@pytest.fixture
def fake(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr(embedder, "_model", model)
    monkeypatch.setattr(embedder, "_preprocess", fake_preprocess)
    return model


def _save(tmp_path, name, color, size=(32, 32)):
    p = tmp_path / name
    Image.new("RGB", size, color).save(p)
    return p


def test_chunks_and_keeps_order(fake, tmp_path):
    reds = [i * 20 for i in range(7)]
    paths = [_save(tmp_path, f"{i}.png", (r, 0, 0)) for i, r in enumerate(reds)]
    out = embedder.embed_images(paths, batch_size=3, pad_to_square=False)
    assert fake.batch_sizes == [3, 3, 1]
    assert out.shape == (7, 512) and out.dtype == np.float32
    assert np.allclose(np.linalg.norm(out, axis=1), 1.0)
    assert list(np.argsort(out[:, 0])) == list(range(7))            # same order as the input


def test_empty_input(fake):
    assert embedder.embed_images([]).shape == (0, 512)


def test_padding_keeps_frame_edges(fake, tmp_path):
    """A green stripe on the right edge of a 16:9 frame: cropped away without padding, kept with it."""
    img = Image.new("RGB", (160, 90), (0, 0, 0))
    ImageDraw.Draw(img).rectangle((140, 0, 159, 89), fill=(0, 255, 0))
    p = tmp_path / "edge.png"
    img.save(p)
    cropped = embedder.embed_images([p], pad_to_square=False)[0]
    padded = embedder.embed_images([p], pad_to_square=True)[0]
    assert cropped[1] == 0                     # no green seen
    assert padded[1] > 0                       # green seen


@pytest.mark.skipif(os.getenv("RUN_CLIP_TESTS") != "1", reason="real CLIP model; set RUN_CLIP_TESTS=1")
def test_real_clip_finds_object_at_edge_only_with_padding(tmp_path, monkeypatch):
    monkeypatch.setattr(embedder, "_model", None)        # undo any fake from other tests
    embedder.load()
    # 16:9 gray frame with a red circle near the right edge, outside CLIP's center crop.
    img = Image.new("RGB", (320, 180), (128, 128, 128))
    ImageDraw.Draw(img).ellipse((262, 60, 316, 114), fill=(220, 20, 20))
    p = tmp_path / "edge.png"
    img.save(p)
    captions = ["a red circle on a gray background", "a plain empty gray background"]
    text = np.stack([embedder.embed_text(c) for c in captions])

    def best(pad):
        return int(np.argmax(text @ embedder.embed_images([p], pad_to_square=pad)[0]))

    assert best(pad=True) == 0        # found with padding
    assert best(pad=False) == 1       # missed with center-crop
