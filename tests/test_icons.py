"""Icons beside text: picture uploads, caching, frames, playlists."""

import json

import pytest

from alpha4200c.config import AppConfig, SerialConfig, SignConfig
from alpha4200c.display import DisplayManager
from alpha4200c.graphics import BUILTIN_ICONS, PictureSlots, Picture
from alpha4200c.models import DisplayRequest, Page
from alpha4200c.protocol import ProtocolError
from alpha4200c.sign import AlphaSign

from .conftest import payloads

SUN16 = BUILTIN_ICONS["sun"][16]
HEART16 = BUILTIN_ICONS["heart"][16]
SUN8 = BUILTIN_ICONS["sun"][8]


def pic_payload(label, pic):
    digits = "".join(r.translate(str.maketrans(".RGA", "0123")) + "\r" for r in pic.rows)
    return f"I{label}{pic.height:02X}{pic.width:02X}{digits}"


def kinds(link):
    return [p[0] for p in payloads(link)]


def make(link, cfg, store, **kw):
    sc = cfg.sign.model_copy(update=kw)
    return DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)


# ----------------------------------------------------------- slot cache
def test_slots_reuse_and_avoid_visible():
    slots = PictureSlots(("O", "P", "Q"))
    a = Picture.of(["R"])
    b = Picture.of(["G"])
    assign, up = slots.plan({a.key: a})
    assert assign == {a.key: "O"} and up == [("O", a)]
    slots.commit(assign, up)
    assert slots.plan({a.key: a}) == ({a.key: "O"}, [])  # cached: no upload
    assign, up = slots.plan({b.key: b}, avoid={"O"})
    assert assign == {b.key: "P"}  # O is on screen: use another file


# ----------------------------------------------------------- single messages
def test_icon_left_of_text(manager, link):
    manager.show(DisplayRequest(text="Hi", icon="sun"))
    assert payloads(link) == [pic_payload("O", SUN16), "AA\x1b b\x14O\x1c3Hi"]


def test_same_icon_not_uploaded_twice(manager, link):
    manager.show(DisplayRequest(text="Hi", icon="sun"))
    manager.show(DisplayRequest(text="Hello", icon="sun", icon_pos="both"))
    assert payloads(link)[1:] == ["AA\x1b b\x14O\x1c3Hi", "AA\x1b b\x14O\x1c3Hello\x14O"]


def test_icon_right_and_new_icon_uses_hidden_file(manager, link):
    manager.show(DisplayRequest(text="Hi", icon="sun"))
    manager.show(DisplayRequest(text="Love", icon="heart", icon_pos="right"))
    assert payloads(link)[2:] == [pic_payload("P", HEART16), "AA\x1b b\x1c3Love\x14P"]


def test_two_line_icons_default_to_8x8(manager, link):
    manager.show(DisplayRequest(layout="double", text="Top", text2="Bot", icon="sun", icon2="sun", font="7high"))
    assert payloads(link) == [pic_payload("O", SUN8), 'AA\x1b"b\x14O\x1c3\x1a3Top\x1b&b\x14O\x1c3\x1a3Bot']


def test_errors(manager, link, cfg, store):
    with pytest.raises(ProtocolError, match="8x8"):
        manager.show(DisplayRequest(layout="double", text="a", text2="b", icon="sun", icon_size=16))
    with pytest.raises(LookupError):
        manager.show(DisplayRequest(text="a", icon="no-such-icon"))
    off = make(link, cfg, store, icon_pool_size=0)
    with pytest.raises(ProtocolError, match="turned off"):
        off.show(DisplayRequest(text="a", icon="sun"))


def test_reinit_uploads_again(manager, link):
    manager.show(DisplayRequest(text="Hi", icon="sun"))
    manager.reinit()
    sent = payloads(link)
    assert sent[-2:] == [pic_payload("O", SUN16), "AA\x1b b\x14O\x1c3Hi"]


# ----------------------------------------------------------- live
def test_live_icon_then_text_updates_are_strings_only(manager, link):
    manager.show(DisplayRequest(text="20C", icon="sun", live=True))
    assert payloads(link) == ["G120C", pic_payload("O", SUN16), "AA\x1b b\x14O\x1c3\x101"]
    manager.show(DisplayRequest(text="21C", live=True))  # icon inherited
    manager.show(DisplayRequest(text="22C", live=True))
    assert payloads(link)[3:] == ["G121C", "G122C"]


def test_live_remove_icon(manager, link):
    manager.show(DisplayRequest(text="x", icon="sun", live=True))
    manager.show(DisplayRequest(text="x", icon="", live=True))
    assert payloads(link)[-1] == "AA\x1b b\x1c3\x101"


def test_live_dynamic_text_with_icon(link, cfg, store):
    import datetime as dt

    from alpha4200c.dynamic import Resolver

    now = [dt.datetime(2026, 12, 10)]
    m = DisplayManager(AlphaSign(link, cfg.sign, cfg.serial), cfg.sign, store, Resolver(now=lambda: now[0]))
    try:
        m.show(DisplayRequest(text="{days_until:12-25}", icon="tree", live=True))
        n = len(payloads(link))
        now[0] = dt.datetime(2026, 12, 11)
        m.refresh_dynamic()
        assert payloads(link)[n:] == ["G114"]  # countdown ticks, frame and picture untouched
    finally:
        m.shutdown()


# ----------------------------------------------------------- playlists
def show(manager, *pages):
    manager.show(DisplayRequest(pages=list(pages)))


def advance(manager):
    with manager._lock:
        manager._rot_timer.cancel()
    manager._advance_rotation(manager._rot_state)


def test_seamless_with_same_icon(manager, link):
    show(manager, Page(text="One", icon="sun", duration=5), Page(text="Two", icon="sun", duration=5))
    assert manager._rot_plan is not None
    frame = [p for p in payloads(link) if p.startswith("AA")]
    assert frame == ["AA\x1b b\x14O\x1c3\x103"]
    n = len(payloads(link))
    advance(manager)
    assert payloads(link)[n:] == ["G3Two"]  # no picture, no text write


def test_seamless_different_icons_falls_back_when_uploads_blank(manager, link):
    show(manager, Page(text="One", icon="sun", duration=5), Page(text="Two", icon="heart", duration=5))
    assert manager._rot_plan is None
    assert manager._rot_seq is not None  # play-once sequence: both icons in their own files
    text = [p for p in payloads(link) if p.startswith("AA")]
    assert text == ["AA\x1b b\x14O\x1c3One\x1b b\x14P\x1c3Two"]


def test_seamless_swaps_icon_in_place_when_allowed(link, cfg, store):
    m = make(link, cfg, store, picture_upload_blanks=False)
    try:
        show(m, Page(text="One", icon="sun", duration=5), Page(text="Two", icon="heart", duration=5))
        assert m._rot_plan is not None
        n = len(payloads(link))
        advance(m)
        assert payloads(link)[n:] == [pic_payload("O", HEART16), "G3Two"]
    finally:
        m.shutdown()


def test_play_once_sequence_with_icons(manager, link):
    show(manager, Page(text="One", icon="sun", mode="roll_up", duration=9),
         Page(text="Two", icon="heart", mode="roll_up", duration=9))
    assert payloads(link) == [
        pic_payload("O", SUN16), pic_payload("P", HEART16),
        "AA\x1b e\x14O\x1c3One\x1b b\x14O\x1c3One\x1b e\x14P\x1c3Two\x1b b\x14P\x1c3Two",
    ]


def test_too_many_icons_for_sequence_falls_back_to_pi_switching(link, cfg, store):
    m = make(link, cfg, store, icon_pool_size=1)
    try:
        show(m, Page(text="One", icon="sun", mode="roll_up", duration=9),
             Page(text="Two", icon="heart", mode="roll_up", duration=9))
        assert m._rot_seq is None and m._rot_timer is not None
        assert payloads(link)[0] == pic_payload("O", SUN16)
        advance(m)
        assert pic_payload("O", HEART16) in payloads(link)  # only one file: reused when the screen changes
    finally:
        m.shutdown()


# ----------------------------------------------------------- API / storage / MQTT
def _app_cfg(tmp_path):
    return AppConfig(serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
                     sign=SignConfig(), data_dir=str(tmp_path))


def test_icon_crud_display_and_reboot(tmp_path):
    from fastapi.testclient import TestClient

    from alpha4200c.api import create_app

    rows = ["RG", "AR"]
    with TestClient(create_app(_app_cfg(tmp_path))) as c:
        assert len(c.get("/api/icons/builtin").json()) == 12
        bad = c.post("/api/icons", json={"name": "x", "rows": ["RG", "R"]})
        assert bad.status_code == 422
        assert c.post("/api/icons", json={"name": "123", "rows": rows}).status_code == 422
        ic = c.post("/api/icons", json={"name": "Logo", "rows": rows}).json()
        assert c.post("/api/icons", json={"name": "logo", "rows": rows}).status_code == 409
        r = c.post("/api/display", json={"text": "Hi", "icon": "logo"})
        assert r.status_code == 200
        r = c.post("/api/display", json={"text": "Hi", "icon": ic["id"]})
        assert r.status_code == 200
        pk = c.get("/api/debug/packets").json()
        assert any("IO0202" in p["decoded"] for p in pk)
        backup = c.get("/api/backup").json()
        assert backup["icons"] == [{"name": "Logo", "data": {"rows": rows}}]
        c.put(f"/api/icons/{ic['id']}", json={"name": "Logo", "rows": ["GG", "GG"]})
    with TestClient(create_app(_app_cfg(tmp_path))) as c:  # reboot
        icons = c.get("/api/icons").json()
        assert [i["data"]["rows"] for i in icons] == [["GG", "GG"]]
        assert c.delete(f"/api/icons/{icons[0]['id']}").status_code == 204
        assert c.post("/api/backup", json={"icons": backup["icons"]}).json()["graphics"] == 1
        assert c.get("/api/icons").json()[0]["data"]["rows"] == rows


def test_mqtt_text_json_with_icon(manager, link, store):
    from alpha4200c.config import MqttConfig
    from alpha4200c.mqtt_bridge import MqttBridge

    bridge = MqttBridge(MqttConfig(), manager, store, lambda: {})
    bridge.handle("text", json.dumps({"text": "Coffee", "icon": "coffee", "icon_size": 16}).encode())
    assert payloads(link)[-1] == "AA\x1b b\x14O\x1c3Coffee"
