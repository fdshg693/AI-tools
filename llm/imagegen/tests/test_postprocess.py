import io
from pathlib import Path

import pytest
from PIL import Image

from imagegen_core import postprocess


def _img(size=(1376, 768), mode="RGB", color=(10, 120, 200)):
    return Image.new(mode, size, color)


def _bytes(img, fmt="PNG"):
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_preview_jpeg_for_opaque():
    data, fmt, w, h = postprocess.make_preview(_img((2752, 1536)))
    assert fmt == "jpeg" and (w, h) == (768, 429)
    with Image.open(io.BytesIO(data)) as img:
        assert img.format == "JPEG" and img.mode == "RGB" and img.size == (w, h)


def test_preview_webp_for_transparent_and_never_upscales():
    img = _img((400, 300), "RGBA", (0, 0, 0, 0))
    data, fmt, w, h = postprocess.make_preview(img, 768)
    assert fmt == "webp" and (w, h) == (400, 300)
    with Image.open(io.BytesIO(data)) as out:
        assert out.mode == "RGBA"


def test_preview_cmyk_becomes_rgb():
    _, fmt, _, _ = postprocess.make_preview(_img((100, 100), "CMYK", (0, 0, 0, 0)))
    assert fmt == "jpeg"


def test_preview_dims_matches_make_preview():
    for size in [(2752, 1536), (1024, 1536), (1360, 768), (500, 500)]:
        _, _, w, h = postprocess.make_preview(_img(size))
        pw, ph = postprocess.preview_dims(*size)
        assert abs(pw - w) <= 1 and abs(ph - h) <= 1


def test_preview_path():
    assert postprocess.preview_path(Path("a/hero.png"), False) == Path("a/hero.preview.jpg")
    assert postprocess.preview_path(Path("a/hero.png"), True) == Path("a/hero.preview.webp")


def test_fit_crop_and_pad():
    src = _img((1376, 768))
    cropped = postprocess.fit(src, (1920, 1080), "crop", (255, 255, 255, 255))
    assert cropped.size == (1920, 1080)
    padded = postprocess.fit(_img((1000, 1000)), (1600, 900), "pad", (0, 0, 0, 0))
    assert padded.size == (1600, 900) and padded.mode == "RGBA"
    assert padded.getpixel((0, 450))[3] == 0  # transparent side bar
    assert padded.getpixel((800, 450))[3] == 255
    white = postprocess.fit(_img((1000, 1000)), (1600, 900), "pad", (255, 255, 255, 255))
    assert white.mode == "RGB" and white.getpixel((0, 450)) == (255, 255, 255)


def test_parse_color():
    assert postprocess.parse_color(None, "png") == (0, 0, 0, 0)
    assert postprocess.parse_color(None, "jpeg") == (255, 255, 255, 255)
    assert postprocess.parse_color("#000", "jpeg") == (0, 0, 0, 255)
    with pytest.raises(postprocess.PostprocessError):
        postprocess.parse_color("transparent", "jpeg")
    with pytest.raises(postprocess.PostprocessError):
        postprocess.parse_color("not-a-colour", "png")


def test_process_keeps_bytes_when_nothing_changes():
    data = _bytes(_img((64, 36)))
    out = postprocess.process(data, "png", None)
    assert out.data == data and not out.converted and not out.fitted


def test_process_fit_and_convert():
    data = _bytes(_img((1376, 768)), "JPEG")
    out = postprocess.process(data, "webp", 80, fit_mode="crop", target=(1920, 1080))
    assert out.fitted and out.converted and out.image.size == (1920, 1080)
    with Image.open(io.BytesIO(out.data)) as img:
        assert img.format == "WEBP" and img.size == (1920, 1080)


def test_encode_transparent_to_jpeg_flattens_on_white():
    img = _img((10, 10), "RGBA", (0, 0, 0, 0))
    with Image.open(io.BytesIO(postprocess.encode(img, "jpeg", None))) as out:
        assert out.mode == "RGB" and out.getpixel((5, 5))[0] > 240
