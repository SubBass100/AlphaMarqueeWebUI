"""Saved playlists (REST, MQTT) and the weekly schedule (playlists + off time)."""

import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from alpha4200c.api import create_app
from alpha4200c.config import AppConfig, MqttConfig, SerialConfig, SignConfig
from alpha4200c.models import DisplayRequest, Page
from alpha4200c.mqtt_bridge import MqttBridge
from alpha4200c.scheduler import WAKE_KEY, Scheduler, active_off, days_label, next_start

from .conftest import payloads

BLANK = "AA\x1b b "
MORNING = [{"text": "GOOD MORNING", "duration": 5}, {"text": "{green}OPEN", "duration": 5}]


class Clock:
    def __init__(self, t: datetime):
        self.t = t

    def __call__(self) -> datetime:
        return self.t


# 2026-12-14 is a Monday
MON = datetime(2026, 12, 14)


def save_playlist(store, name, pages):
    return store.create_graphic("playlist", name, {"pages": pages})


def rule(store, **data):
    base = {"action": "playlist", "days": list(range(7)), "enabled": True, "name": "", "until": None,
            "playlist": None, "last_run": None, "last_error": None}
    r = store.create_schedule({**base, **data})
    # created "long ago", so starts after it count
    store._db.execute("UPDATE schedules SET created_at=0, updated_at=0 WHERE id=?", (r["id"],))
    store._db.commit()
    return store.get_schedule(r["id"])


# ------------------------------------------------------------------ pure helpers
def test_windows_and_labels():
    off = {"days": [0, 1, 2, 3, 4], "time": "23:00", "until": "06:30"}
    assert active_off(off, MON.replace(hour=23, minute=30))[1] == datetime(2026, 12, 15, 6, 30)
    assert active_off(off, datetime(2026, 12, 15, 6, 0))  # Tue early morning: still Monday's window
    assert active_off(off, datetime(2026, 12, 15, 6, 30)) is None
    # Saturday 05:00: Friday's window has ended, and Saturday has none
    assert active_off(off, datetime(2026, 12, 19, 5, 0)) is not None  # Fri 23:00 -> Sat 06:30
    assert active_off(off, datetime(2026, 12, 20, 5, 0)) is None  # Sun: no Sat window
    assert next_start({"days": [5], "time": "09:30"}, MON) == datetime(2026, 12, 19, 9, 30)
    assert days_label([0, 1, 2, 3, 4]) == "Weekdays" and days_label([6, 5]) == "Weekends"
    assert days_label([0, 2]) == "Mon, Wed"


# ------------------------------------------------------------------ scheduler on a manager
def test_playlist_rule_fires_once(manager, link, store):
    pl = save_playlist(store, "Morning", MORNING)
    rule(store, playlist=pl["id"], days=[0], time="07:00")
    clock = Clock(MON.replace(hour=6, minute=59))
    sch = Scheduler(store, manager, now=clock)
    sch.tick()
    assert manager.source == "startup" or manager.state.kind == "clear"
    clock.t = MON.replace(hour=7, minute=0, second=10)
    sch.tick()
    assert manager.source == "schedule:Morning" and [p.text for p in manager.state.pages] == ["GOOD MORNING", "{green}OPEN"]
    manager.show(DisplayRequest(text="manual"))
    clock.t += timedelta(minutes=5)
    sch.tick()  # already handled: the manual message stays
    assert manager.state.pages[0].text == "manual"
    assert store.get_schedule(1)["last_error"] is None


def test_missed_start_caught_up_at_boot_only_latest(manager, store):
    a = save_playlist(store, "A", [{"text": "A"}])
    b = save_playlist(store, "B", [{"text": "B"}])
    rule(store, playlist=a["id"], days=[0], time="07:00")
    rule(store, playlist=b["id"], days=[0], time="09:00")
    Scheduler(store, manager, now=Clock(MON.replace(hour=10))).tick()  # Pi was off 6:00-10:00
    assert manager.source == "schedule:B"
    assert all(r["last_run"] for r in store.list_schedules())  # A is marked handled, not replayed later


def test_new_rule_does_not_fire_for_a_past_start(manager, store):
    pl = save_playlist(store, "A", [{"text": "A"}])
    now = datetime.now().replace(second=0, microsecond=0)
    start = now - timedelta(minutes=2)
    store.create_schedule({"action": "playlist", "playlist": pl["id"], "days": [start.weekday()],
                           "time": start.strftime("%H:%M"), "enabled": True})  # made after its start time
    Scheduler(store, manager, now=Clock(now)).tick()
    assert manager.state.kind == "clear"


def test_deleted_playlist_reports_error(manager, store):
    pl = save_playlist(store, "A", [{"text": "A"}])
    rule(store, playlist=pl["id"], days=[0], time="07:00")
    store.delete_graphic("playlist", pl["id"])
    Scheduler(store, manager, now=Clock(MON.replace(hour=7, minute=1))).tick()
    assert store.get_schedule(1)["last_error"] == "the playlist was deleted"


def test_off_period_blanks_and_restores(manager, link, store):
    manager.show(DisplayRequest(pages=[Page(text="ONE", duration=5), Page(text="TWO", duration=5)]))
    rule(store, action="off", days=[0], time="22:00", until="06:00")
    clock = Clock(MON.replace(hour=21, minute=59))
    sch = Scheduler(store, manager, now=clock)
    sch.tick()
    assert manager.blanked is None
    n = len(payloads(link))
    clock.t = MON.replace(hour=22, minute=0, second=5)
    sch.tick()
    assert manager.blanked and payloads(link)[n:] == [BLANK]
    assert manager.snapshot()["showing"]["kind"] == "clear" and manager._rot_state is None
    # a message sent while off is kept, not drawn
    r = manager.show(DisplayRequest(text="LATER"))
    assert r.deferred and payloads(link)[n:] == [BLANK]
    sch.tick()
    assert payloads(link)[n:] == [BLANK]  # no repeat writes
    # an alert still shows, then the sign goes blank again
    manager.alert(__import__("alpha4200c.models", fromlist=["AlertRequest"]).AlertRequest(text="DOOR", seconds=60))
    assert payloads(link)[-1] == "AA\x1b c\x1c1DOOR"  # alerts flash
    manager.cancel_alert()
    assert payloads(link)[-1] == BLANK
    clock.t = datetime(2026, 12, 15, 6, 0)
    sch.tick()
    assert manager.blanked is None and payloads(link)[-1] == "AA\x1b b\x1c3LATER"


def test_wake_ends_the_off_period_until_the_next(manager, link, store):
    manager.show(DisplayRequest(text="HI"))
    rule(store, action="off", days=list(range(7)), time="22:00", until="06:00")
    clock = Clock(MON.replace(hour=23))
    sch = Scheduler(store, manager, now=clock)
    sch.tick()
    assert manager.blanked
    assert sch.wake() and manager.blanked is None and payloads(link)[-1] == "AA\x1b b\x1c3HI"
    sch.tick()
    assert manager.blanked is None  # stays awake
    # a reboot: a new scheduler reads the wake time from the store
    Scheduler(store, manager, now=clock).tick()
    assert manager.blanked is None and store.get(WAKE_KEY)
    clock.t = datetime(2026, 12, 15, 22, 0)  # next night
    sch.tick()
    assert manager.blanked


def test_wake_does_not_cover_rules_added_later(manager, store):
    rule(store, action="off", days=list(range(7)), time="22:00", until="06:00")
    clock = Clock(MON.replace(hour=23))
    sch = Scheduler(store, manager, now=clock)
    sch.tick()
    assert sch.wake() and manager.blanked is None
    clock.t = MON.replace(hour=23, minute=10)
    later = store.create_schedule({"action": "off", "days": list(range(7)), "time": "23:05", "until": "23:40",
                                   "enabled": True})
    store._db.execute("UPDATE schedules SET updated_at=? WHERE id=?", (clock.t.timestamp(), later["id"]))
    store._db.commit()
    sch.tick()
    assert manager.blanked  # the new rule's period is not covered by the earlier wake
    assert sch.describe(store.get_schedule(1))["woken"] and sch.describe(store.get_schedule(later["id"]))["active"]


def test_disabled_rules_do_nothing(manager, store):
    rule(store, action="off", days=list(range(7)), time="00:00", until="23:59", enabled=False)
    Scheduler(store, manager, now=Clock(MON.replace(hour=12))).tick()
    assert manager.blanked is None


# ------------------------------------------------------------------ REST + MQTT
def _client(tmp_path):
    cfg = AppConfig(serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
                    sign=SignConfig(), data_dir=str(tmp_path))
    return TestClient(create_app(cfg))


def test_playlist_api_crud_show_and_reboot(tmp_path):
    with _client(tmp_path) as c:
        r = c.post("/api/playlists", json={"name": "Morning", "pages": MORNING})
        assert r.status_code == 201 and r.json()["count"] == 2
        pid = r.json()["id"]
        assert c.post("/api/playlists", json={"name": "morning", "pages": MORNING}).status_code == 409
        assert c.post("/api/playlists", json={"name": "123", "pages": MORNING}).status_code == 422
        assert c.post("/api/playlists", json={"name": "Empty", "pages": []}).status_code == 422
        assert c.get("/api/playlists/Morning").json()["id"] == pid  # by name
        assert c.get("/api/status").json()["playlists"] == [{"id": pid, "name": "Morning"}]
        shown = c.post("/api/playlists/morning/show").json()
        assert shown["ok"] and shown["display"]["source"] == "playlist:Morning"
        assert shown["display"]["base"]["pages"][1]["text"] == "{green}OPEN"
        upd = c.put(f"/api/playlists/{pid}", json={"name": "Breakfast", "pages": MORNING[:1]}).json()
        assert upd["name"] == "Breakfast" and upd["count"] == 1
        assert c.post("/api/playlists/nope/show").status_code == 404
        s = c.post("/api/schedules", json={"playlist": "Breakfast", "days": [0, 1], "time": "07:00"})
        assert s.status_code == 201 and s.json()["playlist"] == pid and s.json()["playlist_name"] == "Breakfast"
        assert c.post("/api/schedules", json={"playlist": "nope", "days": [0], "time": "07:00"}).status_code == 422
        off = c.post("/api/schedules", json={"action": "off", "days": [5, 6], "time": "23:00", "until": "08:00",
                                            "name": "Night"}).json()
        assert off["days_label"] == "Weekends" and off["next_run"]
        over = c.get("/api/schedules").json()
        assert len(over["rules"]) == 2 and over["now"]
        backup = c.get("/api/backup").json()
    with _client(tmp_path) as c:  # reboot: all still there
        assert [p["name"] for p in c.get("/api/playlists").json()] == ["Breakfast"]
        assert len(c.get("/api/schedules").json()["rules"]) == 2
    assert backup["playlists"][0]["name"] == "Breakfast"
    assert backup["schedules"][0]["playlist"] == "Breakfast"  # by name in backups
    with _client(tmp_path / "fresh") as c:  # restore on a new SD card
        assert c.post("/api/backup", json=backup).json()["ok"]
        pls = c.get("/api/playlists").json()
        rules = c.get("/api/schedules").json()["rules"]
        assert [p["name"] for p in pls] == ["Breakfast"]
        assert {r["action"] for r in rules} == {"playlist", "off"}
        assert next(r for r in rules if r["action"] == "playlist")["playlist"] == pls[0]["id"]
        assert c.post("/api/backup", json=backup).json()["ok"]  # restoring twice doesn't duplicate rules
        assert len(c.get("/api/schedules").json()["rules"]) == 2


def test_schedule_api_off_now_and_wake(tmp_path):
    with _client(tmp_path) as c:
        c.post("/api/display", json={"text": "HELLO"})
        now = datetime.now()
        start = (now - timedelta(minutes=5)).strftime("%H:%M")
        end = (now + timedelta(minutes=30)).strftime("%H:%M")
        r = c.post("/api/schedules", json={"action": "off", "days": list(range(7)), "time": start, "until": end})
        sid = r.json()["id"]
        assert r.json()["active"]
        st = c.get("/api/status").json()["display"]
        assert st["blank"] and st["showing"]["kind"] == "clear" and st["base"]["pages"][0]["text"] == "HELLO"
        assert c.get("/api/schedules").json()["off"]["rule"] == sid
        assert c.post(f"/api/schedules/{sid}/run").status_code == 422
        w = c.post("/api/schedules/wake").json()
        assert w["woke"] and w["display"]["blank"] is None
        # deleting the rule while off turns the sign back on too
        c.post("/api/schedules", json={"action": "off", "days": list(range(7)), "time": start,
                                       "until": (now + timedelta(minutes=40)).strftime("%H:%M")})
        rid = c.get("/api/schedules").json()["rules"][-1]["id"]
        assert c.get("/api/status").json()["display"]["blank"]
        assert c.delete(f"/api/schedules/{rid}").status_code == 204
        assert c.get("/api/status").json()["display"]["blank"] is None
        bad = c.post("/api/schedules", json={"action": "off", "days": [0], "time": "22:00"})
        assert bad.status_code == 422


def test_run_rule_now(tmp_path):
    with _client(tmp_path) as c:
        c.post("/api/playlists", json={"name": "Lunch", "pages": [{"text": "LUNCH"}]})
        sid = c.post("/api/schedules", json={"playlist": "Lunch", "days": [0], "time": "12:00"}).json()["id"]
        assert c.post(f"/api/schedules/{sid}/run").json()["display"]["source"] == "schedule:Lunch"
        # toggling only "enabled" keeps the rule's history
        upd = c.put(f"/api/schedules/{sid}", json={"playlist": "Lunch", "days": [0], "time": "12:00",
                                                   "enabled": False}).json()
        assert upd["enabled"] is False


def test_mqtt_playlist_topic(manager, store):
    save_playlist(store, "Evening", [{"text": "GOOD NIGHT"}])
    bridge = MqttBridge(MqttConfig(), manager, store, lambda: {})
    bridge.handle("playlist", b"evening")
    assert manager.source == "mqtt playlist:Evening"
    bridge.handle("playlist", json.dumps({"id": 1}).encode())
    assert manager.state.pages[0].text == "GOOD NIGHT"
    try:
        bridge.handle("playlist", b"nope")
        raise AssertionError("expected an error")
    except ValueError as e:
        assert "nope" in str(e)
