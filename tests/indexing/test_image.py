from PIL import Image

from vsearch.models.image import CLIP_MEAN_RGB, pad_to_square


def test_wide_frame_is_letterboxed_not_cropped():
    img = Image.new("RGB", (160, 90), (255, 0, 0))
    out = pad_to_square(img)
    assert out.size == (160, 160)
    assert out.getpixel((0, 0)) == CLIP_MEAN_RGB             # bar above
    assert out.getpixel((0, 35)) == (255, 0, 0)              # left edge of the frame is kept
    assert out.getpixel((159, 124)) == (255, 0, 0)           # right edge too
    assert out.getpixel((80, 159)) == CLIP_MEAN_RGB          # bar below


def test_tall_frame_padded_left_right():
    out = pad_to_square(Image.new("RGB", (90, 160), (0, 255, 0)))
    assert out.size == (160, 160)
    assert out.getpixel((0, 80)) == CLIP_MEAN_RGB
    assert out.getpixel((80, 80)) == (0, 255, 0)


def test_square_unchanged_and_mode_converted():
    img = Image.new("L", (50, 50), 7)
    out = pad_to_square(img)
    assert out.size == (50, 50) and out.mode == "RGB"
