"""alpha-anim v1 format: validation, sprites, text layers, AI-style files."""

import pytest

from alpha4200c import graphics_format as gf


def doc(**kw):
    base = {"format": "alpha-anim", "version": 1, "kind": "animation", "width": 4, "height": 2,
            "frames": [{"rows": ["R...", "..GA"]}]}
    base.update(kw)
    return base


def errors(d):
    with pytest.raises(gf.FormatError) as ei:
        gf.validate(d)
    return [e["message"] for e in ei.value.errors]


def test_minimal_document_normalizes():
    n = gf.validate(doc())
    assert n["frames"] == [{"delay_ms": 200, "rows": ["R...", "..GA"]}]
    assert (n["x"], n["y"], n["repeat"]) == (0, 0, 0)


def test_custom_palette_maps_to_canonical():
    n = gf.validate(doc(palette={" ": "off", "r": "red", "o": "orange"}, frames=[{"rows": ["r o ", "  oo"]}]))
    assert n["frames"][0]["rows"] == ["R.A.", "..AA"]


def test_errors_name_frame_row_and_column():
    msgs = errors(doc(frames=[{"rows": ["R...", "..GA"]}, {"rows": ["R..X", "..GA"]}]))
    assert msgs == ["frames[1].rows[0]: row 0, column 3: character 'X' is not in the palette "
                    "(use one of '.' 'R' 'G' 'A')"]
    msgs = errors(doc(frames=[{"rows": ["R..", "..GA"]}]))
    assert "frames[0].rows[0]: row 0 is 3 characters long, expected exactly 4 (the width)" in msgs
    msgs = errors(doc(frames=[{"rows": ["R..."]}]))
    assert msgs == ["frames[0].rows: has 1 rows, expected exactly 2 (the document's height)"]


def test_header_errors():
    msgs = errors({"format": "gif", "version": 2, "width": 300, "height": 20, "frames": []})
    assert any(m.startswith("format:") for m in msgs)
    assert any(m.startswith("version:") for m in msgs)
    assert any("width: must be between 1 and 200" in m for m in msgs)
    assert any("height: must be between 1 and 16" in m for m in msgs)
    assert errors(doc(x=198))[0].startswith("x: x + width")


def test_sprites_expand_into_frames_with_transparency():
    d = doc(width=6, height=3, frames=[{"rows": ["GGGGGG", "......", "......"]}],
            sprites={"ball": ["RR", "R."]},
            frames_from_sprites=[
                {"delay_ms": 100, "place": [{"sprite": "ball", "x": 0, "y": 1}]},
                {"base": 0, "place": [{"sprite": "ball", "x": 4, "y": 0}, {"sprite": "ball", "x": 5, "y": 2}]},
            ])
    n = gf.validate(d)
    assert [f["rows"] for f in n["frames"]] == [
        ["GGGGGG", "......", "......"],
        ["......", "RR....", "R....."],
        ["GGGGRR", "....R.", ".....R"],  # base frame kept, '.' in the sprite is transparent, clipped at edges
    ]
    assert n["frames"][1]["delay_ms"] == 100


def test_sprite_errors():
    msgs = errors(doc(sprites={"a": ["RR", "R"]}, frames_from_sprites=[{"place": [{"sprite": "b"}]}]))
    assert "sprites['a']: all rows of a sprite must have the same length" in msgs
    assert any("unknown sprite 'b'" in m for m in msgs)


def test_icon_rules():
    ok = gf.validate({"format": "alpha-anim", "version": 1, "kind": "icon", "width": 2, "height": 1,
                      "frames": [{"rows": ["RA"]}]})
    assert ok["kind"] == "icon"
    msgs = errors({"format": "alpha-anim", "version": 1, "kind": "icon", "width": 20, "height": 1,
                   "frames": [{"rows": ["R" * 20]}]})
    assert any("width: must be between 1 and 16" in m for m in msgs)


def test_text_layers_baked_over_and_area():
    d = doc(width=20, height=7, x=10, frames=[{"rows": ["." * 20] * 7}],
            text=[{"text": "I", "x": 12, "y": 0, "color": "green", "font": "7high", "mode": "over"},
                  {"text": "SALE", "x": 120, "mode": "area", "color": "red"}])
    n = gf.validate(d)
    baked = gf.bake(n)[0]
    assert baked[0][2:7] == ".GGG."  # 'I' drawn at sign x=12 -> picture x=2
    assert gf.area_text(n)["side"] == "right"
    msgs = errors(doc(text=[{"text": "x", "color": "blue"}]))
    assert msgs == ["text[0].color: must be red, green or amber (got 'blue')"]


def test_stats_and_export_roundtrip():
    n = gf.validate(doc(frames=[{"rows": ["R...", "...."]}, {"rows": ["R...", "...."]}, {"rows": ["....", "...."]}]))
    st = gf.stats(n)
    assert st["frames"] == 3 and st["distinct_frames"] == 2 and st["cycle_ms"] == 600
    again = gf.validate(gf.to_document("x", "animation", n))
    assert again["frames"] == n["frames"]


# A file the way another AI is likely to write it from docs/animation-format.md
AI_GOOD = {
    "format": "alpha-anim", "version": 1, "kind": "animation", "name": "bouncing ball",
    "width": 16, "height": 16, "palette": {".": "off", "R": "red", "G": "green", "A": "amber"},
    "default_delay_ms": 120, "repeat": 3,
    "sprites": {"ball": [".AA.", "AAAA", "AAAA", ".AA."]},
    "frames_from_sprites": [{"place": [{"sprite": "ball", "x": 6, "y": y}]} for y in (0, 3, 6, 9, 12, 9, 6, 3)],
}


def test_ai_style_good_file():
    n = gf.validate(AI_GOOD)
    assert len(n["frames"]) == 8 and n["repeat"] == 3
    assert n["frames"][4]["rows"][12:16] == [".......AA.......", "......AAAA......", "......AAAA......", ".......AA......."]


def test_ai_style_bad_file_lists_every_problem():
    bad = {
        "format": "alpha-anim", "version": 1, "kind": "animation", "width": 8, "height": 2,
        "frames": [
            {"delay_ms": 0, "rows": ["RRRRRRRR", "RRRRRRR"]},
            {"rows": ["WWWWWWWW", "........"]},
        ],
        "colour": "red",
    }
    msgs = errors(bad)
    assert "frames[0].delay_ms: must be between 1 and 60000, got 0" in msgs
    assert "frames[0].rows[1]: row 1 is 7 characters long, expected exactly 8 (the width)" in msgs
    assert any(m.startswith("frames[1].rows[0]: row 0, column 0: character 'W'") for m in msgs)


def test_examples_in_the_spec_are_valid():
    import json
    import re
    from pathlib import Path

    md = (Path(__file__).resolve().parents[1] / "docs" / "animation-format.md").read_text()
    blocks = [json.loads(b) for b in re.findall(r"```json\n(.*?)```", md, re.S) if '"format"' in b]
    assert len(blocks) == 2
    for b in blocks:
        gf.validate(b)


def test_validate_endpoint(tmp_path):
    from fastapi.testclient import TestClient

    from alpha4200c.api import create_app
    from alpha4200c.config import AppConfig, SerialConfig

    cfg = AppConfig(serial=SerialConfig(mode="mock"), data_dir=str(tmp_path))
    with TestClient(create_app(cfg)) as c:
        r = c.post("/api/graphics/validate", json=AI_GOOD).json()
        assert r["ok"] and r["stats"]["frames"] == 8 and len(r["preview"]["frames"]) == 8
        r = c.post("/api/graphics/validate", json={"format": "alpha-anim"}).json()
        assert not r["ok"] and r["errors"]
        assert c.post("/api/graphics/validate", content=b"{nope").status_code == 422
        assert c.get("/api/icons").json() == []  # nothing saved


def test_yellow_and_other_stand_ins_are_read_with_a_warning():
    doc = {"format": "alpha-anim", "version": 1, "kind": "icon", "width": 4, "height": 2,
           "frames": [{"rows": ["YY.r", " 123"]}]}
    n = gf.validate(doc)
    assert n["frames"][0]["rows"] == ["AA.R", "..RGA"[1:]]
    assert any("'Y' (yellow)" in w and "amber" in w for w in n["warnings"])
    assert len([w for w in n["warnings"] if "'Y'" in w]) == 1  # one warning per character


def test_unknown_character_error_lists_the_palette():
    doc = {"format": "alpha-anim", "version": 1, "kind": "icon", "width": 2, "height": 1,
           "frames": [{"rows": ["XR"]}]}
    with pytest.raises(gf.FormatError) as e:
        gf.validate(doc)
    assert "use one of '.' 'R' 'G' 'A'" in e.value.errors[0]["message"]


def test_custom_palette_wins_over_stand_ins():
    doc = {"format": "alpha-anim", "version": 1, "kind": "icon", "width": 2, "height": 1,
           "palette": {"Y": "green", "R": "red"}, "frames": [{"rows": ["YR"]}]}
    n = gf.validate(doc)
    assert n["frames"][0]["rows"] == ["GR"] and not any("'Y'" in w for w in n["warnings"])
