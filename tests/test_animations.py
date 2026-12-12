"""Animations: frames in picture files, played by the sign from hold pages."""

import pytest

from alpha4200c import graphics_format as gf
from alpha4200c.config import AppConfig, SerialConfig, SignConfig
from alpha4200c.display import DisplayManager
from alpha4200c.models import DisplayRequest, Page
from alpha4200c.protocol import ProtocolError
from alpha4200c.sign import AlphaSign

from .conftest import payloads

# icons take O..V (8), so the animation files are W, X, Y, Z
BLINK = {
    "format": "alpha-anim", "version": 1, "kind": "animation", "width": 4, "height": 2, "x": 10, "y": 3,
    "frames": [{"delay_ms": 250, "rows": ["RRRR", "RRRR"]}, {"delay_ms": 4250, "rows": ["GG..", "..GG"]}],
}


def full(rows, x, y, w=200, h=16):
    """Expected frame: rows placed at x,y on an off w x h picture, as sign digits."""
    grid = [["0"] * w for _ in range(h)]
    for r, row in enumerate(rows):
        for c, ch in enumerate(row):
            grid[y + r][x + c] = ".RGA".index(ch).__str__()
    return ["".join(g) for g in grid]


def pic(label, digit_rows):
    return f"I{label}{len(digit_rows):02X}{len(digit_rows[0]):02X}" + "".join(r + "\r" for r in digit_rows)


F0 = pic("W", full(["RRRR", "RRRR"], 10, 3))
F1 = pic("X", full(["GG..", "..GG"], 10, 3))
# 250 ms = 1 no-hold page; 4250 ms = 1 hold page (4 s) + 1 no-hold page (0.25 s)
CYCLE = "\x1b b\x09\x14W" + "\x1b b\x14X" + "\x1b b\x09\x14X"


def save(store, name, doc):
    norm = gf.validate(doc)
    norm.pop("warnings")
    return store.create_graphic("animation", name, norm)


@pytest.fixture
def amanager(link, cfg, store):
    sc = cfg.sign.model_copy(update={"anim_pool_size": 4})
    m = DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)
    yield m
    m.shutdown()


def test_loop_forever_one_text_file(amanager, link, store):
    save(store, "blink", BLINK)
    amanager.show(DisplayRequest(anim="blink"))
    assert payloads(link) == [F0, F1, "AA" + CYCLE]


def test_frames_cached_and_by_id(amanager, link, store):
    g = save(store, "blink", BLINK)
    amanager.show(DisplayRequest(anim="blink"))
    amanager.show(DisplayRequest(text="Hi"))
    amanager.show(DisplayRequest(anim=g["id"]))
    assert payloads(link)[3:] == ["AA\x1b b\x1c3Hi", "AA" + CYCLE]  # no picture re-upload


def test_identical_frames_uploaded_once(amanager, link, store):
    doc = {**BLINK, "frames": [BLINK["frames"][0], BLINK["frames"][1], {"delay_ms": 250, "rows": ["RRRR", "RRRR"]}]}
    save(store, "blink", doc)
    amanager.show(DisplayRequest(anim="blink"))
    assert payloads(link) == [F0, F1, "AA" + CYCLE + "\x1b b\x09\x14W"]


def test_area_text_beside_picture(amanager, link, store):
    doc = {**BLINK, "x": 0, "text": [{"text": "Hi", "x": 6, "y": 4, "color": "red", "font": "5high", "mode": "area"}]}
    save(store, "blink", doc)
    amanager.show(DisplayRequest(anim="blink"))
    # picture keeps its own width, padded to the 16-pixel line at y=3
    p0 = pic("W", full(["RRRR", "RRRR"], 0, 3, w=4))
    p1 = pic("X", full(["GG..", "..GG"], 0, 3, w=4))
    text = "\x1c1\x1a1Hi"
    assert payloads(link) == [
        p0, p1,
        "AA\x1b b\x09\x14W" + text + "\x1b b\x14X" + text + "\x1b b\x09\x14X" + text,
    ]


def test_repeat_then_hold_last_frame(amanager, link, store):
    save(store, "blink", {**BLINK, "repeat": 2, "hold_last_ms": 8000})
    amanager.show(DisplayRequest(anim="blink"))
    last = "\x1b b\x14X"
    assert payloads(link)[-1] == "AA" + CYCLE * 2 + last * 2  # 8 s = 2 hold pages
    assert amanager._anim_timer is not None
    amanager._anim_timer.cancel()
    amanager._settle_anim(amanager.state)  # played: the last frame stays (hold replaces hold)
    assert payloads(link)[-1] == "AA" + last
    assert len(payloads(link)) == 4  # no picture upload
    amanager.refresh_dynamic()
    assert len(payloads(link)) == 4  # ticker leaves it alone


def test_page_transition_brings_in_first_frame(amanager, link, store):
    save(store, "blink", BLINK)
    amanager.show(DisplayRequest(anim="blink", mode="roll_up"))
    assert payloads(link)[-1] == "AA\x1b e\x14W" + CYCLE[len("\x1b b\x09\x14W"):]


def test_playlist_sequence_with_animation(amanager, link, store):
    save(store, "blink", BLINK)
    amanager.show(DisplayRequest(pages=[Page(anim="blink", duration=9), Page(text="Hi", mode="roll_up", duration=9)]))
    assert amanager._rot_plan is None and amanager._rot_seq is not None
    # cycle is 4.5 s: two cycles fill 9 s; then "Hi" rolls up and holds (1 + 4 s, then 1 copy)
    assert payloads(link) == [F0, F1, "AA" + CYCLE * 2 + "\x1b e\x1c3Hi\x1b b\x1c3Hi"]
    assert amanager._rot_seq.est_seconds == [9.0, 9.0]


def test_hold_playlist_with_animation_is_not_seamless(amanager, store):
    save(store, "blink", BLINK)
    amanager.show(DisplayRequest(pages=[Page(anim="blink", duration=5), Page(text="Hi", duration=5)]))
    assert amanager._rot_plan is None


def test_too_many_frames_for_sequence_falls_back_to_pi(link, cfg, store):
    sc = cfg.sign.model_copy(update={"anim_pool_size": 2})
    m = DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)
    try:
        save(store, "blink", BLINK)
        save(store, "other", {**BLINK, "frames": [{"delay_ms": 250, "rows": ["AAAA", "...."]}]})
        m.show(DisplayRequest(pages=[Page(anim="blink", duration=9), Page(anim="other", duration=9)]))
        assert m._rot_seq is None and m._rot_timer is not None
        assert payloads(link)[:2] == [F0, F1]
    finally:
        m.shutdown()


def test_errors(amanager, manager, store):
    save(store, "blink", BLINK)
    with pytest.raises(ProtocolError, match="turned off"):
        manager.show(DisplayRequest(anim="blink"))  # default config: anim_pool_size 0
    with pytest.raises(ProtocolError, match="unknown animation"):
        amanager.show(DisplayRequest(anim="nope"))
    save(store, "many", {**BLINK, "frames": [{"delay_ms": 100, "rows": [c * 4, c * 4]} for c in "RGA."] + [
        {"delay_ms": 100, "rows": ["R...", "...."]}]})
    with pytest.raises(ProtocolError, match="5 different frames"):
        amanager.show(DisplayRequest(anim="many"))


def test_report_warns_and_refuses(amanager):
    norm = gf.validate({**BLINK, "frames": [{"delay_ms": 50, "rows": ["RRRR", "RRRR"]}]})
    r = amanager.anim_report(norm)
    assert r["fits"] and "shorter than the sign can show" in r["warnings"][0]
    assert r["picture"] == "200x16" and r["upload_seconds"] > 3
    frames = [{"delay_ms": 3000, "rows": [c * 4, "...."]} for c in "RGA"] + [{"delay_ms": 3000, "rows": ["R...", "...."]},
                                                                              {"delay_ms": 3000, "rows": [".R..", "...."]}]
    r = amanager.anim_report(gf.validate({**BLINK, "frames": frames}))
    assert not r["fits"] and "5 different frames" in r["errors"][0]


# ----------------------------------------------------------- API / storage
def _app(tmp_path, **sign):
    from fastapi.testclient import TestClient

    from alpha4200c.api import create_app

    cfg = AppConfig(serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
                    sign=SignConfig(anim_pool_size=4, **sign), data_dir=str(tmp_path))
    return TestClient(create_app(cfg))


def test_plan_reports_path_and_reason(link, cfg, store):
    """The dashboard's dry run names the path the playlist would take, and why."""
    sc = cfg.sign.model_copy(update={"anim_pool_size": 2})
    m = DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)
    try:
        save(store, "blink", BLINK)
        save(store, "other", {**BLINK, "frames": [{"delay_ms": 250, "rows": ["AAAA", "...."]}]})
        before = len(payloads(link))
        seq = m.plan_playlist(DisplayRequest(pages=[Page(anim="blink", duration=9), Page(text="Hi", duration=9)]))
        assert seq["path"] == "sequence" and seq["anim_frames"] == 2 and seq["anim_pool"] == 2
        # a duplicated page shares its frames: still fits
        dup = m.plan_playlist(DisplayRequest(pages=[Page(anim="blink", duration=9)] * 2 + [Page(text="Hi", duration=9)]))
        assert dup["path"] == "sequence" and dup["anim_frames"] == 2
        pool = m.plan_playlist(DisplayRequest(pages=[Page(anim="blink", duration=9), Page(anim="other", duration=9)]))
        assert pool["path"] == "pi" and "3 different frames" in pool["reason"] and "anim_pool_size" in pool["reason"]
        seamless = m.plan_playlist(DisplayRequest(pages=[Page(text="A", duration=5), Page(text="B", duration=5)]))
        assert seamless["path"] == "seamless"
        assert m.plan_playlist(DisplayRequest(pages=[Page(anim="gone", duration=5), Page(text="B")]))["path"] == "invalid"
        assert len(payloads(link)) == before  # a dry run writes nothing
    finally:
        m.shutdown()


def test_plan_text_memory_reason(link, cfg, store):
    sc = cfg.sign.model_copy(update={"anim_pool_size": 2, "text_file_size": 120})
    m = DisplayManager(AlphaSign(link, sc, cfg.serial), sc, store)
    try:
        save(store, "blink", BLINK)
        r = m.plan_playlist(DisplayRequest(pages=[Page(anim="blink", duration=60), Page(text="Hi", duration=5)]))
        assert r["path"] == "pi" and "too many pages for the sign's text memory" in r["reason"]
        assert "lower repeat" in r["reason"]
    finally:
        m.shutdown()


def test_api_crud_display_reboot_backup(tmp_path):
    with _app(tmp_path) as c:
        bad = c.post("/api/animations", json={**BLINK, "name": "x", "frames": [{"rows": ["RRRR"]}]})
        assert bad.status_code == 422 and "frames[0]" in str(bad.json())
        r = c.post("/api/animations", json={**BLINK, "name": "blink"})
        assert r.status_code == 201 and r.json()["sign"]["fits"]
        gid = r.json()["id"]
        assert c.post("/api/animations", json={**BLINK, "name": "Blink"}).status_code == 409
        lst = c.get("/api/animations").json()
        assert lst[0]["name"] == "blink" and lst[0]["frames"] == 2 and lst[0]["thumb"] == ["RRRR", "RRRR"]
        v = c.post("/api/graphics/validate", json=BLINK).json()
        assert v["sign"]["fits"] and v["sign"]["distinct_frames"] == 2
        assert c.post("/api/display", json={"anim": "blink"}).status_code == 200
        assert c.get("/api/debug/packets").json()  # something was sent
        plan = c.post("/api/playlist/plan", json={"pages": [{"anim": str(gid), "duration": 9},
                                                             {"anim": str(gid), "duration": 9}]}).json()
        assert plan["path"] in ("sequence", "pi") and plan["anim_frames"] == 2
        exported = c.get(f"/api/animations/{gid}/export").json()
        assert gf.validate(exported)["frames"][1]["rows"] == ["GG..", "..GG"]
        backup = c.get("/api/backup").json()
        assert backup["animations"][0]["name"] == "blink"
        upd = c.put(f"/api/animations/{gid}", json={**BLINK, "name": "blink", "repeat": 3})
        assert upd.status_code == 200 and upd.json()["data"]["repeat"] == 3
    with _app(tmp_path) as c:  # reboot
        assert c.get("/api/status").json()["display"]["base"]["pages"][0]["anim"] == "blink"
        assert c.get(f"/api/animations/{gid}").json()["data"]["repeat"] == 3
        assert c.delete(f"/api/animations/{gid}").status_code == 204
        assert c.get("/api/animations").json() == []
        r = c.post("/api/backup", json=backup).json()
        assert r["graphics"] == 1
        assert c.get("/api/animations").json()[0]["name"] == "blink"
        bad_backup = {**backup, "animations": [{"name": "broken", "data": {"width": 3}}]}
        assert c.post("/api/backup", json=bad_backup).json()["graphics"] == 0


def test_nohold_timing_saved(tmp_path):
    with _app(tmp_path) as c:
        t = c.put("/api/sign/timing", json={"nohold_seconds": 0.4}).json()
        assert t["nohold_seconds"] == 0.4 and t["hold_seconds"] == 4.0


def test_mqtt_text_json_with_animation(amanager, link, store):
    import json

    from alpha4200c.config import MqttConfig
    from alpha4200c.mqtt_bridge import MqttBridge

    save(store, "blink", BLINK)
    bridge = MqttBridge(MqttConfig(), amanager, store, lambda: {})
    bridge.handle("text", json.dumps({"anim": "blink"}).encode())
    assert payloads(link) == [F0, F1, "AA" + CYCLE]


def test_long_upload_answers_pending_instead_of_timing_out(tmp_path, monkeypatch):
    """A big animation is tens of seconds of uploads: the request must not fail."""
    from fastapi.testclient import TestClient

    import alpha4200c.api as api_mod
    from alpha4200c.api import create_app

    monkeypatch.setattr(api_mod, "WRITE_TIMEOUT", 0.05)
    cfg = AppConfig(serial=SerialConfig(mode="mock", inter_packet_delay=0.3, allocate_delay=0),
                    sign=SignConfig(anim_pool_size=4), data_dir=str(tmp_path))
    with TestClient(create_app(cfg)) as c:
        c.post("/api/animations", json={**BLINK, "name": "blink"})
        r = c.post("/api/display", json={"anim": "blink"})
        assert r.status_code == 200 and r.json()["pending"] >= 1
        import time
        time.sleep(1.5)
        sent = [p["decoded"] for p in c.get("/api/debug/packets").json()]
        assert any("AA" in d and "<14>X" in d for d in sent)  # the upload finished in the background
