import time

from alpha4200c.models import AlertRequest, DisplayRequest, Page

from .conftest import payloads


def texts(link):
    """TEXT-file writes only (skip allocation/strings)."""
    return [p for p in payloads(link) if p.startswith("AA")]


def test_timed_rotation_shows_one_page_at_a_time(manager, link):
    manager.show(DisplayRequest(pages=[
        Page(text="One", duration=1, color="red", repeat=True),
        Page(text="Two", duration=2, color="green", mode="roll_up", repeat=True),
    ]))
    assert texts(link) == ["AA\x1b b\x1c1One"]
    rot = manager.snapshot()["rotation"]
    assert rot["index"] == 0 and rot["count"] == 2 and rot["seconds"] == 1
    time.sleep(1.2)
    assert texts(link)[-1] == "AA\x1b e\x1c2Two"
    assert manager.snapshot()["rotation"]["index"] == 1
    time.sleep(2.1)
    assert texts(link)[-1] == "AA\x1b b\x1c1One"  # wrapped around


def test_blank_duration_uses_default(manager, link, cfg):
    manager.show(DisplayRequest(pages=[Page(text="A", duration=3), Page(text="B")]))
    steps = manager._steps(manager.state)
    assert [s for _, s in steps] == [3, cfg.sign.rotation_default_seconds]


def test_two_line_pages_shown_together(manager, link):
    manager.show(DisplayRequest(pages=[
        Page(text="Top", position="top", duration=1, repeat=True),
        Page(text="Bottom", position="bottom", repeat=True),
        Page(text="Solo", duration=1, repeat=True),
    ]))
    assert texts(link) == ['AA\x1b"b\x1c3Top\x1b&b\x1c3Bottom']
    assert manager.snapshot()["rotation"]["count"] == 2
    time.sleep(1.2)
    assert texts(link)[-1] == "AA\x1b b\x1c3Solo"


def test_no_durations_keeps_sign_native_rotation(manager, link):
    manager.show(DisplayRequest(pages=[Page(text="A", mode="rotate"), Page(text="B", mode="rotate")]))
    assert texts(link) == ["AA\x1b a\x1c3A\x1b a\x1c3B"]  # one file, sign times the pages
    assert manager.snapshot()["rotation"] is None


def test_alert_pauses_then_restarts_rotation(manager, link):
    manager.show(DisplayRequest(pages=[Page(text="One", duration=1), Page(text="Two", duration=1)]))
    manager.alert(AlertRequest(text="ALERT", seconds=60))
    assert manager.snapshot()["rotation"] is None
    time.sleep(1.2)
    assert texts(link)[-1] == "AA\x1b c\x1c1ALERT"  # rotation did not overwrite the alert
    manager.cancel_alert()
    # restarts at the first page: the seamless frame is rewritten and slot 3 holds "One"
    assert texts(link)[-1] == "AA\x1b b\x1c3\x103"
    assert "G3One" in payloads(link)
    assert manager.snapshot()["rotation"]["index"] == 0


def test_new_message_stops_rotation(manager, link):
    manager.show(DisplayRequest(pages=[Page(text="One", duration=1), Page(text="Two", duration=1)]))
    manager.show(DisplayRequest(text="Static"))
    time.sleep(1.2)
    assert texts(link)[-1] == "AA\x1b b\x1c3Static"
    assert manager.snapshot()["rotation"] is None


def test_api_accepts_duration(tmp_path):
    from fastapi.testclient import TestClient

    from alpha4200c.api import create_app
    from alpha4200c.config import AppConfig, SerialConfig, SignConfig

    cfg = AppConfig(serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
                    sign=SignConfig(restore_on_startup=False), data_dir=str(tmp_path))
    with TestClient(create_app(cfg)) as c:
        bad = c.post("/api/display", json={"pages": [{"text": "x", "duration": 0.5}]})
        assert bad.status_code == 422
        ok = c.post("/api/display", json={"pages": [{"text": "a", "duration": 10}, {"text": "b", "duration": 20}]})
        assert ok.json()["display"]["rotation"]["seconds"] == 10
