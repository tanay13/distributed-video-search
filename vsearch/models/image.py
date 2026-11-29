"""Image helpers for the embedder. PIL only (no torch), so they are cheap to import and test."""
from PIL import Image

# CLIP's normalization mean as 0-255 RGB. Padding with it gives ~0 after normalization, so the bars add
# as little signal as possible (black bars would be a strong "dark" feature).
CLIP_MEAN_RGB = (122, 117, 104)


def pad_to_square(img: Image.Image, fill: tuple[int, int, int] = CLIP_MEAN_RGB) -> Image.Image:
    """Letterbox: put the image in the middle of a square canvas instead of cropping it.

    CLIP's preprocess resizes the short side to 224 and center-crops. For a 16:9 frame that drops
    ~44% of the width, so objects near the left/right edge are never seen. After padding, the crop is a no-op.
    """
    img = img.convert("RGB")
    w, h = img.size
    if w == h:
        return img
    side = max(w, h)
    canvas = Image.new("RGB", (side, side), fill)
    canvas.paste(img, ((side - w) // 2, (side - h) // 2))
    return canvas
