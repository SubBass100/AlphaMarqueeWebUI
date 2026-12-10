import time

import pytest

from alpha4200c.models import AlertRequest, DisplayRequest, Page
from alpha4200c.protocol import ProtocolError

from .conftest import payloads


def test_initialize_allocates(manager, link):
    manager.initialize()
    sent = payloads(link)
    pool = "".join(f"{lbl}BL00400000" for lbl in "3456789B")  # 8 rotation STRING files
    icons = "".join(f"{lbl}DL10102000" for lbl in "OPQRSTUV")  # 8 icon pictures, 16x16 tri-color
    assert sent[0] == "E$AAU0400FF001BL004000002BL00400000" + pool + icons
    assert sent[1].startswith("AA\x1b b")  # clear


def test_text_message(manager, link):
    manager.show(DisplayRequest(text="Hello", color="green", mode="rotate"))
    assert payloads(link)[-1] == "AA\x1b a\x1c2Hello"


def test_default_color_applied(manager, link):
    manager.show(DisplayRequest(text="Hi"))
    assert payloads(link)[-1] == "AA\x1b b\x1c3Hi"


def test_multi_page_rotation(manager, link):
    manager.show(
        DisplayRequest(
            pages=[Page(text="One", color="red", mode="rotate"), Page(text="Two", mode="special", special="twinkle")]
        )
    )
    assert payloads(link)[-1] == "AA\x1b a\x1c1One\x1b n0\x1c3Two"


def test_double_layout_text(manager, link):
    manager.show(DisplayRequest(text="Top", text2="Bot", color="red", color2="green"))
    assert payloads(link)[-1] == 'AA\x1b"b\x1c1Top\x1b&b\x1c2Bot'


def test_live_zero_flicker(manager, link):
    manager.show(DisplayRequest(text="12:00", live=True, color="green"))
    first = payloads(link)
    assert first == ["G112:00", "AA\x1b b\x1c2\x101"]  # string first, then frame

    manager.show(DisplayRequest(text="12:01", live=True))  # inherits frame
    manager.show(DisplayRequest(text="12:01", live=True))  # unchanged -> nothing
    after = payloads(link)
    assert after[len(first):] == ["G112:01"]


def test_live_frame_rewritten_on_style_change(manager, link):
    manager.show(DisplayRequest(text="A", live=True, color="green"))
    manager.show(DisplayRequest(text="A", live=True, color="red"))
    assert payloads(link)[-2:] == ["G1A", "AA\x1b b\x1c1\x101"]


def test_live_double(manager, link):
    manager.show(DisplayRequest(text="t", text2="b", live=True, layout="double", color="red", color2="amber"))
    assert payloads(link) == ["G1t", "G2b", 'AA\x1b"b\x1c1\x101\x1b&b\x1c3\x102']
    manager.show(DisplayRequest(text2="B2", live=True))
    assert payloads(link)[-1] == "G2B2"


def test_live_strips_tags_and_truncates(manager, link, cfg):
    manager.show(DisplayRequest(text="{red}" + "x" * 200, live=True))
    s = payloads(link)[0]
    assert s == "G1" + "x" * cfg.sign.string_size


def test_text_after_live_invalidates_frame(manager, link):
    manager.show(DisplayRequest(text="1", live=True))
    manager.show(DisplayRequest(text="normal"))
    manager.show(DisplayRequest(text="2", live=True))
    assert payloads(link)[-2:] == ["G12", "AA\x1b b\x1c3\x101"]


def test_alert_restores_and_defers(manager, link):
    manager.show(DisplayRequest(text="base"))
    manager.alert(AlertRequest(text="FIRE", seconds=1))
    assert payloads(link)[-1] == "AA\x1b c\x1c1FIRE"
    r = manager.show(DisplayRequest(text="newbase"))
    assert r.deferred and not r.futures
    assert manager.snapshot()["alert"]["active"]
    time.sleep(1.3)
    assert manager.snapshot()["alert"] is None
    assert payloads(link)[-1] == "AA\x1b b\x1c3newbase"


def test_cancel_alert(manager, link):
    manager.show(DisplayRequest(text="base"))
    manager.alert(AlertRequest(text="x", seconds=60))
    assert manager.cancel_alert() is not None
    assert payloads(link)[-1] == "AA\x1b b\x1c3base"
    assert manager.cancel_alert() is None


def test_oversize_rejected_without_state_change(manager):
    manager.show(DisplayRequest(text="ok"))
    with pytest.raises(ProtocolError):
        manager.show(DisplayRequest(pages=[Page(text="x" * 2000)] * 2))
    assert manager.state.pages[0].text == "ok"


def test_state_persist_and_restore(manager, link, store, cfg):
    from alpha4200c.display import DisplayManager

    manager.show(DisplayRequest(text="remember me", color="red"))
    m2 = DisplayManager(manager.sign, cfg.sign, store)
    m2.initialize()
    assert payloads(link)[-1] == "AA\x1b b\x1c1remember me"


def test_reinit_resends_frame(manager, link):
    manager.show(DisplayRequest(text="1", live=True))
    manager.reinit()
    assert payloads(link)[-3:][0].startswith("E$")
    assert payloads(link)[-1] == "AA\x1b b\x1c3\x101"
