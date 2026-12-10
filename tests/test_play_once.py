"""Timed playlists that play each page's transition once, then hold it.

The sign runs the whole playlist from one TEXT file: each page is followed by
hold-mode copies of itself, sized from the sign's own pause per page.
"""

import time

from alpha4200c.config import AppConfig, SerialConfig, SignConfig
from alpha4200c.display import DisplayManager
from alpha4200c.models import DisplayRequest, Page
from alpha4200c.sign import AlphaSign

from .conftest import payloads

ONE_ROLL = "\x1b e\x1c3One"
ONE_HOLD = "\x1b b\x1c3One"
TWO_ROLL = "\x1b e\x1c3Two"
TWO_HOLD = "\x1b b\x1c3Two"


def texts(link):
    return [p for p in payloads(link) if p.startswith("AA")]


def show(manager, *pages):
    manager.show(DisplayRequest(pages=list(pages)))


def test_transition_once_then_hold_in_one_file(manager, link):
    # hold 4 s, transition 1 s (defaults): 9 s = roll (1+4) + 1 hold copy (4)
    show(manager, Page(text="One", mode="roll_up", duration=9), Page(text="Two", mode="roll_up", duration=9))
    assert texts(link) == ["AA" + ONE_ROLL + ONE_HOLD + TWO_ROLL + TWO_HOLD]
    rot = manager.snapshot()["rotation"]
    assert rot["sign_timed"] and rot["seamless"] and rot["count"] == 2
    assert rot["seconds"] == 9
    assert manager._rot_timer is None  # the sign runs it, the Pi sends nothing more


def test_longer_page_gets_more_hold_copies(manager, link):
    show(manager, Page(text="One", mode="roll_up", duration=17), Page(text="Two", mode="roll_up", duration=5))
    assert texts(link) == ["AA" + ONE_ROLL + ONE_HOLD * 3 + TWO_ROLL]
    assert manager._rot_seq.est_seconds == [17, 5]


def test_repeat_page_loops_its_transition(manager, link):
    show(manager, Page(text="One", mode="roll_up", duration=9),
         Page(text="Two", mode="roll_up", duration=10, repeat=True))
    assert texts(link) == ["AA" + ONE_ROLL + ONE_HOLD + TWO_ROLL * 2]


def test_all_repeat_keeps_pi_timed_switching(manager, link):
    show(manager, Page(text="One", mode="roll_up", duration=5, repeat=True),
         Page(text="Two", mode="roll_up", duration=5, repeat=True))
    assert texts(link) == ["AA" + ONE_ROLL]
    assert manager._rot_seq is None and manager._rot_timer is not None


def test_continuous_modes_always_loop(manager, link):
    show(manager, Page(text="One", mode="rotate", duration=5), Page(text="Two", mode="rotate", duration=5))
    assert manager._rot_seq is None  # nothing to "play once" in a scrolling message
    assert texts(link) == ["AA\x1b a\x1c3One"]


def test_two_line_screens_copy_both_lines(manager, link):
    show(manager,
         Page(text="T", position="top", mode="wipe_up", duration=9), Page(text="B", position="bottom", mode="wipe_up"),
         Page(text="Solo", mode="roll_up", duration=5))
    assert texts(link) == ['AA\x1b"i\x1c3T\x1b&i\x1c3B\x1b"b\x1c3T\x1b&b\x1c3B\x1b e\x1c3Solo']


def test_too_big_for_one_file_falls_back_to_pi_switching(link, cfg, store):
    sc = cfg.sign.model_copy(update={"text_file_size": 64})
    m = DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)
    try:
        m.show(DisplayRequest(pages=[Page(text="One", mode="roll_up", duration=60),
                                     Page(text="Two", mode="roll_up", duration=60)]))
        assert m._rot_seq is None and m._rot_timer is not None
        # current screen only, padded with hold copies up to the file size
        (t,) = texts(link)
        assert t.startswith("AA" + ONE_ROLL + ONE_HOLD) and "Two" not in t
        assert len(t) - 2 <= 64
    finally:
        m.shutdown()


def test_set_timing_rebuilds_and_persists(manager, link, store):
    show(manager, Page(text="One", mode="roll_up", duration=9), Page(text="Two", mode="roll_up", duration=9))
    t = manager.set_timing(2.0)
    assert t["hold_seconds"] == 2.0
    # 9 s = roll (1+2) + 3 copies of 2 s
    assert texts(link)[-1] == "AA" + ONE_ROLL + ONE_HOLD * 3 + TWO_ROLL + TWO_HOLD * 3
    assert store.get("sign_timing") == {"hold_seconds": 2.0}


def test_dynamic_refresh_does_not_rewrite_unchanged(manager, link):
    show(manager, Page(text="One", mode="roll_up", duration=9), Page(text="Two", mode="roll_up", duration=9))
    n = len(payloads(link))
    assert manager.refresh_dynamic() == []
    assert len(payloads(link)) == n


def test_position_estimate_moves_through_pages(manager, link):
    show(manager, Page(text="One", mode="roll_up", duration=9), Page(text="Two", mode="roll_up", duration=9))
    manager._rot_seq.started_at = time.time() - 10
    rot = manager.snapshot()["rotation"]
    assert rot["index"] == 1 and rot["approximate"]
    assert 7 <= rot["next_in"] <= 8.5


def test_timing_api_and_backup(tmp_path):
    from fastapi.testclient import TestClient

    from alpha4200c.api import create_app

    cfg = AppConfig(serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
                    sign=SignConfig(), data_dir=str(tmp_path))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/sign/timing").json()["hold_seconds"] == 4.0
        assert c.put("/api/sign/timing", json={"hold_seconds": 0.1}).status_code == 422
        assert c.put("/api/sign/timing", json={"hold_seconds": 3.5}).json()["hold_seconds"] == 3.5
        assert c.get("/api/status").json()["timing"]["hold_seconds"] == 3.5
        backup = c.get("/api/backup").json()
        assert backup["sign_timing"]["hold_seconds"] == 3.5
    with TestClient(create_app(cfg)) as c:  # after a "reboot"
        assert c.get("/api/sign/timing").json()["hold_seconds"] == 3.5
