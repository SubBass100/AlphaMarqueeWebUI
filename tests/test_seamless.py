"""Blank-free playlist rotation: after the first screen, only STRING files change."""

import datetime as dt
import time

from alpha4200c.config import SignConfig
from alpha4200c.display import DisplayManager
from alpha4200c.dynamic import Resolver
from alpha4200c.models import DisplayRequest, Page
from alpha4200c.sign import AlphaSign

from .conftest import payloads


def show(manager, *pages):
    manager.show(DisplayRequest(pages=list(pages)))


def advance(manager):
    """Jump to the next screen without waiting for the timer."""
    with manager._lock:
        manager._rot_timer.cancel()
    manager._advance_rotation(manager._rot_state)


def after(link, n):
    return payloads(link)[n:]


def test_same_color_pages_swap_one_string(manager, link):
    show(manager, Page(text="OPEN", duration=5), Page(text="CLOSED", duration=5))
    first = payloads(link)
    assert first == ["G3OPEN", "AA\x1b b\x1c3\x103"]  # string, then the frame once
    assert manager.snapshot()["rotation"]["seamless"] is True
    advance(manager)
    assert after(link, len(first)) == ["G3CLOSED"]  # no TEXT write -> no blank
    n = len(payloads(link))
    advance(manager)
    assert after(link, n) == ["G3OPEN"]


def test_different_colors_share_one_frame(manager, link):
    show(manager, Page(text="OPEN", color="green", duration=5),
         Page(text="Coffee", color="amber", duration=5),
         Page(text="SALE", color="red", duration=5))
    frame = [p for p in payloads(link) if p.startswith("AA")]
    assert len(frame) == 1
    body = frame[0]
    assert "\x1c2\x103" in body and "\x1c3\x104" in body and "\x1c1\x105" in body
    n = len(payloads(link))
    advance(manager)
    assert after(link, n) == ["G3", "G4Coffee"]  # clear green slot, fill amber slot
    n = len(payloads(link))
    advance(manager)
    assert after(link, n) == ["G4", "G5SALE"]
    assert not [p for p in payloads(link) if p.startswith("AA")][1:]  # still just one frame


def test_clear_then_fill_sent_back_to_back(manager, link):
    show(manager, Page(text="A", color="green", duration=5), Page(text="B", color="red", duration=5))
    n = len(link.history())
    advance(manager)
    link.flush()
    swaps = link.history()[n:]
    assert [h["label"] for h in swaps] == ["string 3", "string 4"]
    assert swaps[1]["ts"] - swaps[0]["ts"] < 0.1  # no inter-packet pause inside a swap


def test_inline_color_tags(manager, link):
    show(manager, Page(text="Hello {green}world", duration=5), Page(text="Plain", duration=5))
    assert payloads(link)[-1] == "AA\x1b b\x1c3\x103\x1c2\x104"
    assert payloads(link)[:2] == ["G3Hello ", "G4world"]
    n = len(payloads(link))
    advance(manager)
    assert after(link, n) == ["G4", "G3Plain"]


def test_two_line_pages(manager, link):
    show(manager,
         Page(text="TEMP 21", position="top", duration=5), Page(text="HUM 40", position="bottom", color="green"),
         Page(text="SUN", position="top", duration=5), Page(text="RAIN", position="bottom", color="green"))
    assert payloads(link)[-1] == 'AA\x1b"b\x1c3\x103\x1b&b\x1c2\x104'
    n = len(payloads(link))
    advance(manager)
    assert after(link, n) == ["G3SUN", "G4RAIN"]


def test_dynamic_values_refresh_in_place(link, cfg, store):
    clock = type("C", (), {"when": dt.datetime(2026, 12, 10, 23, 59), "__call__": lambda s: s.when})()
    m = DisplayManager(AlphaSign(link, cfg.sign, cfg.serial), cfg.sign, store, Resolver(now=clock))
    m.show(DisplayRequest(pages=[Page(text="{days_until:12-25} days", duration=60), Page(text="Hi", duration=60)]))
    n = len(payloads(link))
    assert m.refresh_dynamic() == []
    clock.when = dt.datetime(2026, 12, 11, 0, 0)
    m.refresh_dynamic()
    assert after(link, n) == ["G314 days"]
    m.shutdown()


def test_transitions_fall_back_to_text_writes(manager, link):
    show(manager, Page(text="One", mode="roll_up", duration=5, repeat=True),
         Page(text="Two", mode="roll_up", duration=5, repeat=True))
    assert manager.snapshot()["rotation"]["seamless"] is False
    assert payloads(link) == ["AA\x1b e\x1c3One"]


def test_mixed_layouts_fall_back(manager, link):
    show(manager, Page(text="T", position="top", duration=5), Page(text="B", position="bottom"),
         Page(text="Solo", duration=5))
    assert manager._rot_plan is None  # not STRING swaps (sign-run sequence instead)


def test_long_text_falls_back(manager, link, cfg):
    show(manager, Page(text="x" * (cfg.sign.string_size + 1), duration=5), Page(text="y", duration=5))
    assert manager._rot_plan is None  # not STRING swaps (sign-run sequence instead)


def test_non_style_tags_fall_back(manager, link):
    show(manager, Page(text="{flash}NOW", duration=5), Page(text="later", duration=5))
    assert manager._rot_plan is None  # not STRING swaps (sign-run sequence instead)


def test_too_many_slots_fall_back(manager, link):
    colors = ["red", "green", "amber", "yellow", "orange", "brown", "dimred", "dimgreen", "rainbow"]
    show(manager, *[Page(text=c, color=c, duration=5) for c in colors])  # 9 slots > pool of 8
    assert manager._rot_plan is None  # not STRING swaps (sign-run sequence instead)


def test_pool_disabled(link, cfg, store):
    sc = cfg.sign.model_copy(update={"string_pool_size": 0})
    m = DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)
    m.show(DisplayRequest(pages=[Page(text="A", duration=5, repeat=True), Page(text="B", duration=5, repeat=True)]))
    assert m.snapshot()["rotation"]["seamless"] is False
    assert payloads(link) == ["AA\x1b b\x1c3A"]
    m.shutdown()


def test_live_then_rotation_then_live(manager, link):
    manager.show(DisplayRequest(text="12:00", live=True))
    show(manager, Page(text="A", duration=5), Page(text="B", duration=5))
    assert payloads(link)[-1] == "AA\x1b b\x1c3\x103"  # rotation frame replaces live frame
    manager.show(DisplayRequest(text="12:01", live=True))
    assert payloads(link)[-2:] == ["G112:01", "AA\x1b b\x1c3\x101"]  # live frame restored


def test_real_timer_switches_without_text_writes(manager, link):
    show(manager, Page(text="One", duration=1), Page(text="Two", duration=1))
    time.sleep(2.3)
    texts = [p for p in payloads(link) if p.startswith("AA")]
    assert len(texts) == 1
    assert payloads(link)[-2:] == ["G3Two", "G3One"]
