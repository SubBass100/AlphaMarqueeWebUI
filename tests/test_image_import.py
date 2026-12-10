"""GIF/PNG import (Pillow): scaling, colour mapping, delays, frame merging."""

import base64
import io

import pytest
from PIL import Image

from alpha4200c import graphics_format as gf
from alpha4200c import imageimport as ii

RED, GREEN, ORANGE, WHITE, BLUE, BLACK = (230, 20, 10), (10, 220, 30), (255, 140, 0), (255, 255, 255), (20, 30, 240), (0, 0, 0)


def gif(frames, durations):
    """A tiny GIF: frames are lists of rows of RGB tuples."""
    imgs = []
    for f in frames:
        im = Image.new("RGB", (len(f[0]), len(f)))
        im.putdata([px for row in f for px in row])
        imgs.append(im)
    buf = io.BytesIO()
    imgs[0].save(buf, format="GIF", save_all=True, append_images=imgs[1:], duration=durations, loop=0)
    return buf.getvalue()


def png(rows, mode="RGB"):
    im = Image.new(mode, (len(rows[0]), len(rows)))
    im.putdata([px for row in rows for px in row])
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_pixel_mapping():
    assert ii.pixel_char(*RED, 60, False) == "R"
    assert ii.pixel_char(*GREEN, 60, False) == "G"
    assert ii.pixel_char(*ORANGE, 60, False) == "A"
    assert ii.pixel_char(*WHITE, 60, False) == "A"  # grey/white -> amber
    assert ii.pixel_char(30, 5, 5, 60, False) == "."  # below threshold
    assert ii.pixel_char(*BLACK, 60, True) == "A"  # inverted black is white
    assert ii.pixel_char(*BLUE, 60, False) in "RG"


def test_gif_frames_delays_and_merging():
    a = [[RED, BLACK], [BLACK, GREEN]]
    b = [[GREEN, GREEN], [BLACK, BLACK]]
    b2 = [[(20, 200, 40), GREEN], [(10, 10, 10), BLACK]]  # different pixels, same on the sign
    raw = gif([a, b, b2], [120, 300, 200])
    frames, warns = ii.convert(raw, ii.Options(width=2, height=2))
    assert frames == [
        {"delay_ms": 120, "rows": ["R.", ".G"]},
        {"delay_ms": 500, "rows": ["GG", ".."]},  # identical third frame merged
    ]
    assert "merged" in warns[0]


def test_fit_fill_stretch_offset_and_scale():
    raw = png([[RED, RED], [RED, RED]])  # 2x2 red square
    fit, _ = ii.convert(raw, ii.Options(width=8, height=4, fit="fit"))
    assert fit[0]["rows"] == ["..RRRR.."] * 4  # scaled x2, centred
    fill, _ = ii.convert(raw, ii.Options(width=8, height=4, fit="fill"))
    assert fill[0]["rows"] == ["RRRRRRRR"] * 4
    st, _ = ii.convert(raw, ii.Options(width=6, height=2, fit="stretch"))
    assert st[0]["rows"] == ["RRRRRR"] * 2
    off, _ = ii.convert(raw, ii.Options(width=8, height=4, fit="fit", scale=0.5, offset_x=-3, offset_y=1))
    # scale 0.5 -> 2x2, centred at x=3, offset -3 -> x=0; y=1+1
    assert off[0]["rows"] == ["........", "........", "RR......", "RR......"]


def test_transparency_is_off():
    raw = png([[(255, 0, 0, 255), (255, 0, 0, 0)]], mode="RGBA")
    frames, _ = ii.convert(raw, ii.Options(width=2, height=1, fit="stretch"))
    assert frames[0]["rows"] == ["R."]


def test_max_frames_and_errors():
    raw = gif([[[RED]], [[GREEN]], [[ORANGE]]], [100, 100, 100])
    frames, warns = ii.convert(raw, ii.Options(width=1, height=1, max_frames=2))
    assert [f["rows"] for f in frames] == [["R"], ["G"]] and "first 2" in warns[0]
    with pytest.raises(ii.ImageImportError, match="not a GIF"):
        ii.convert(b"hello", ii.Options())


def test_document_validates():
    raw = gif([[[RED, GREEN]], [[GREEN, RED]]], [100, 250])
    doc, _ = ii.to_document(raw, ii.Options(width=2, height=1), x=5, y=3, name="blinky", repeat=2)
    n = gf.validate(doc)
    assert (n["x"], n["y"], n["repeat"], n["name"]) == (5, 3, 2, "blinky")
    assert [f["delay_ms"] for f in n["frames"]] == [100, 250]


def test_endpoint(tmp_path):
    from fastapi.testclient import TestClient

    from alpha4200c.api import create_app
    from alpha4200c.config import AppConfig, SerialConfig, SignConfig

    cfg = AppConfig(serial=SerialConfig(mode="mock"), sign=SignConfig(anim_pool_size=4), data_dir=str(tmp_path))
    raw = gif([[[RED, BLACK]], [[BLACK, GREEN]]], [100, 100])
    with TestClient(create_app(cfg)) as c:
        url = "data:image/gif;base64," + base64.b64encode(raw).decode()
        r = c.post("/api/graphics/import-image", json={"data": url, "width": 20, "height": 10, "x": 3}).json()
        assert r["ok"] and r["stats"]["frames"] == 2 and r["sign"]["fits"]
        assert r["normalized"]["x"] == 3 and len(r["preview"]["frames"][0]) == 10
        icon = c.post("/api/graphics/import-image",
                      json={"data": base64.b64encode(raw).decode(), "kind": "icon", "width": 16, "height": 16}).json()
        assert icon["ok"] and icon["normalized"]["kind"] == "icon"
        assert any("one frame" in w["message"] for w in icon["warnings"])
        bad = c.post("/api/graphics/import-image", json={"data": base64.b64encode(b"nope").decode()})
        assert bad.status_code == 422
        assert c.get("/api/animations").json() == []  # nothing saved
