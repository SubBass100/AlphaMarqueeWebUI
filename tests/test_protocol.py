import pytest

from alpha4200c import protocol as p


def test_frame_layout():
    pkt = p.frame("AA\x1b bHELLO")
    assert pkt == b"\x00\x00\x00\x00\x00\x01Z00\x02AA\x1b bHELLO\x04"


def test_frame_enforces_min_nuls():
    assert p.frame("X", wakeup_nuls=1).startswith(b"\x00" * 5 + b"\x01")
    assert p.frame("X", wakeup_nuls=10).startswith(b"\x00" * 10 + b"\x01")


def test_memory_config():
    payload = p.memory_config(
        [p.FileSpec("A", "text", 1024), p.FileSpec("1", "string", 64), p.FileSpec("2", "string", 125)]
    )
    assert payload == "E$AAU0400FF001BL004000002BL007D0000"


def test_memory_config_rejects_big_string():
    with pytest.raises(p.ProtocolError):
        p.memory_config([p.FileSpec("1", "string", 126)])


def test_write_text_hold_segment():
    seg = p.text_segment(p.color_code("green") + "HI", mode="hold")
    assert p.write_text("A", [seg]) == "AA\x1b b\x1c2HI"


def test_live_frame_embeds_string():
    seg = p.text_segment(p.color_code("amber") + p.call_string("1"), mode="hold")
    assert seg == "\x1b b\x1c3\x101"


def test_write_string():
    assert p.write_string("1", "12:34") == "G112:34"


def test_two_line_positions():
    assert p.text_segment("x", position="top", mode="rotate") == '\x1b"ax'
    assert p.text_segment("x", position="bottom", mode="hold") == "\x1b&bx"


@pytest.mark.parametrize(
    "name,code",
    [("rotate", "a"), ("hold", "b"), ("flash", "c"), ("roll_up", "e"), ("automode", "o"), ("compressed_rotate", "t")],
)
def test_mode_codes(name, code):
    assert p.mode_code(name) == code


def test_special_mode():
    assert p.mode_code("special", "twinkle") == "n0"
    with pytest.raises(p.ProtocolError):
        p.mode_code("special")


def test_color_and_font_codes():
    assert p.color_code("red") == "\x1c1"
    assert p.color_code("yellow") == "\x1c8"
    assert p.color_code("rainbow") == "\x1c9"
    assert p.font_code("5high") == "\x1a1"
    assert p.font_code("7high") == "\x1a3"
    assert p.font_code("10high") == "\x1a6"
    assert p.font_code("full") == "\x1a9"
    with pytest.raises(p.ProtocolError):
        p.color_code("purple")


def test_sanitize_blocks_injection():
    evil = "hi\x04\x01Z00\x02E$\x1b"
    assert p.sanitize(evil) == "hiZ00E$"
    assert p.sanitize("café\n") == "cafe "


def test_translate_tags():
    assert p.translate_tags("{red}A{green}B") == "\x1c1A\x1c2B"
    assert p.translate_tags("{font:7high}{speed:3}x") == "\x1a3\x17x"
    assert p.translate_tags("{flash}!{/flash}") == "\x071!\x070"
    assert p.translate_tags("{{red}") == "{red}"
    assert p.translate_tags("{unknown}") == "{unknown}"
    assert p.translate_tags("{time}") == "\x13"


def test_strip_tags():
    assert p.strip_tags("{red}12:{green}34 {nope}") == "12:34 {nope}"


def test_describe():
    assert p.describe(p.frame("AA\x1b bX")) == "<NUL x5><SOH>Z00<STX>AA<ESC> bX<EOT>"


def test_catalog_has_tables():
    c = p.catalog()
    assert {x["name"] for x in c["colors"]} >= {"red", "green", "amber", "rainbow"}
    assert any(f["name"] == "full" and f["height"] == 16 for f in c["fonts"])
