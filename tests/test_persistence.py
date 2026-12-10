"""Everything the user creates must survive a service restart (reboot / update)."""

import json

import pytest
from fastapi.testclient import TestClient

from alpha4200c.api import create_app
from alpha4200c.config import AppConfig, SerialConfig, SignConfig, load_config


def make_cfg(data_dir):
    return AppConfig(
        serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
        sign=SignConfig(),
        data_dir=str(data_dir),
    )


def boot(data_dir):
    """A fresh app process on the same data folder, like after a reboot."""
    return TestClient(create_app(make_cfg(data_dir)))


DRAFT = {
    "v": 1, "ctype": "countdown", "layout": "single", "text1": "{days_until:12-25} days",
    "playlist": [{"text": "OPEN", "duration": 5, "mode": "hold", "position": "middle"}],
    "plSeconds": "5", "alert": {"text": "DOOR", "seconds": "20"},
}


def test_draft_survives_restart(tmp_path):
    with boot(tmp_path) as c:
        assert c.get("/api/draft").json() == {}
        assert c.put("/api/draft", json=DRAFT).status_code == 200
    with boot(tmp_path) as c:
        assert c.get("/api/draft").json() == DRAFT


def test_draft_validation(tmp_path):
    with boot(tmp_path) as c:
        assert c.put("/api/draft", content=b"[1,2]").status_code == 422
        assert c.put("/api/draft", content=b"nope").status_code == 422
        assert c.put("/api/draft", content=b"{" + b'"x":"' + b"a" * 2_200_000 + b'"}').status_code == 413


def test_presets_and_sign_state_survive_restart(tmp_path):
    with boot(tmp_path) as c:
        c.post("/api/presets", json={"name": "Open", "request": {"text": "OPEN"}})
        c.post("/api/display", json={"pages": [{"text": "A", "duration": 5}, {"text": "B", "duration": 5}]})
    with boot(tmp_path) as c:
        s = c.get("/api/status").json()
        assert [p["name"] for p in s["presets"]] == ["Open"]
        assert s["display"]["source"] == "restored"
        assert s["display"]["rotation"]["count"] == 2  # timed rotation resumes


def test_recent_messages(tmp_path):
    with boot(tmp_path) as c:
        c.post("/api/display", json={"text": "one"})
        c.post("/api/display", json={"text": "two", "color": "red"})
        c.post("/api/display", json={"text": "one"})  # moves to the top, no duplicate
        for t in ("1", "12", "12:", "12:3"):  # live typing collapses to one entry
            c.post("/api/display", json={"text": t, "live": True})
        recent = [r["request"] for r in c.get("/api/recent").json()]
        assert recent == [{"text": "12:3", "live": True}, {"text": "one"}, {"text": "two", "color": "red"}]
    with boot(tmp_path) as c:
        assert len(c.get("/api/recent").json()) == 3
        assert c.delete("/api/recent").status_code == 204
        assert c.get("/api/recent").json() == []


def test_recent_capped(tmp_path):
    with boot(tmp_path) as c:
        for i in range(30):
            c.post("/api/display", json={"text": f"m{i}"})
        recent = c.get("/api/recent").json()
        assert len(recent) == 20 and recent[0]["request"]["text"] == "m29"


def test_backup_restore_into_fresh_install(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    with boot(old) as c:
        c.post("/api/presets", json={"name": "Open", "request": {"text": "OPEN", "color": "green"}})
        c.post("/api/presets", json={"name": "Xmas", "request": {"text": "{days_until:12-25}", "live": True}})
        c.put("/api/draft", json=DRAFT)
        c.post("/api/display", json={"text": "hello"})
        r = c.get("/api/backup")
        assert "attachment" in r.headers["content-disposition"]
        backup = r.json()
    assert len(backup["presets"]) == 2 and backup["draft"] == DRAFT

    with boot(new) as c:
        c.post("/api/presets", json={"name": "open", "request": {"text": "stale"}})  # same name, other case
        r = c.post("/api/backup", json=backup)
        assert r.status_code == 200, r.text
        presets = {p["name"].lower(): p for p in c.get("/api/presets").json()}
        assert len(presets) == 2 and presets["open"]["request"]["text"] == "OPEN"  # merged by name
        assert c.get("/api/draft").json() == DRAFT
        assert c.get("/api/recent").json()[0]["request"]["text"] == "hello"


def test_backup_rejects_garbage(tmp_path):
    with boot(tmp_path) as c:
        assert c.post("/api/backup", json={"presets": [{"name": ""}]}).status_code == 422


def test_relative_data_dir_is_anchored_to_config_folder(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "config.yaml").write_text("data_dir: ./data\n")
    elsewhere = tmp_path / "somewhere-else"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # e.g. started from the home folder
    monkeypatch.delenv("ALPHA_DATA_DIR", raising=False)
    cfg = load_config(project / "config.yaml")
    assert cfg.data_dir == str((project / "data").resolve())


def test_status_reports_db_path(tmp_path):
    with boot(tmp_path) as c:
        assert c.get("/api/status").json()["storage"]["db_path"].endswith("alpha4200c.db")
