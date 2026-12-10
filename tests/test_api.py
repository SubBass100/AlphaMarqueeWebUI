import pytest
from fastapi.testclient import TestClient

from alpha4200c.api import create_app
from alpha4200c.config import AppConfig, SerialConfig, SignConfig


@pytest.fixture
def client(tmp_path):
    cfg = AppConfig(
        serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
        sign=SignConfig(restore_on_startup=False),
        data_dir=str(tmp_path),
    )
    with TestClient(create_app(cfg)) as c:
        yield c


def test_index_and_catalog(client):
    assert "LED" in client.get("/").text
    assert client.get("/api/catalog").json()["colors"][0]["name"] == "red"


def test_status(client):
    s = client.get("/api/status").json()
    assert s["serial"]["target"] == "mock"
    assert s["mqtt"]["enabled"] is False
    assert s["display"]["showing"]["kind"] == "clear"


def test_display_and_clear(client):
    r = client.post("/api/display", json={"text": "Hi", "color": "green", "mode": "rotate"})
    assert r.status_code == 200, r.text
    assert r.json()["display"]["showing"]["pages"][0]["text"] == "Hi"
    r = client.post("/api/display", json={"text": "1", "live": True})
    assert r.json()["display"]["showing"]["kind"] == "live"
    assert client.post("/api/clear").json()["display"]["showing"]["kind"] == "clear"


def test_validation_errors(client):
    assert client.post("/api/display", json={"text": "x", "color": "purple"}).status_code == 422
    assert client.post("/api/display", json={}).status_code == 422
    assert client.post("/api/display", json={"text": "x", "mode": "special"}).status_code == 422
    big = {"pages": [{"text": "x" * 2000}] * 2}
    assert client.post("/api/display", json=big).status_code == 422


def test_alert_endpoints(client):
    r = client.post("/api/alert", json={"text": "ALERT", "seconds": 30})
    assert r.json()["display"]["alert"]["active"]
    assert client.delete("/api/alert").status_code == 200
    assert client.delete("/api/alert").status_code == 404


def test_preset_crud(client):
    body = {"name": "Open", "request": {"text": "OPEN", "color": "green"}}
    created = client.post("/api/presets", json=body)
    assert created.status_code == 201
    pid = created.json()["id"]
    assert client.post("/api/presets", json=body).status_code == 409
    body["request"]["text"] = "WE ARE OPEN"
    assert client.put(f"/api/presets/{pid}", json=body).json()["request"]["text"] == "WE ARE OPEN"
    shown = client.post(f"/api/presets/{pid}/show").json()
    assert shown["display"]["source"] == "preset:Open"
    assert len(client.get("/api/presets").json()) == 1
    assert client.delete(f"/api/presets/{pid}").status_code == 204
    assert client.get(f"/api/presets/{pid}").status_code == 404


def test_packet_log(client):
    client.post("/api/display", json={"text": "Hi"})
    pk = client.get("/api/debug/packets").json()
    assert pk[0]["decoded"].endswith("<EOT>")
