import json

import pytest

from alpha4200c.config import MqttConfig
from alpha4200c.models import PresetIn, DisplayRequest
from alpha4200c.mqtt_bridge import MqttBridge

from .conftest import payloads


@pytest.fixture
def bridge(manager, store):
    return MqttBridge(MqttConfig(), manager, store, lambda: {})


def test_text_plain(bridge, link):
    bridge.handle("text", b"Hello")
    assert payloads(link)[-1] == "AA\x1b b\x1c3Hello"


def test_text_json(bridge, link):
    bridge.handle("text", json.dumps({"text": "Hi", "color": "red", "mode": "flash"}).encode())
    assert payloads(link)[-1] == "AA\x1b c\x1c1Hi"


def test_live_plain_keeps_frame(bridge, link):
    bridge.handle("live", json.dumps({"text": "20C", "color": "green"}).encode())
    bridge.handle("live", b"21C")
    assert payloads(link)[-1] == "G121C"


def test_alert_and_clear(bridge, manager, link):
    bridge.handle("alert", b"DOORBELL")
    assert manager.alert_active
    manager.cancel_alert()
    bridge.handle("clear", b"")
    assert manager.state.kind == "clear"


def test_preset_by_name(bridge, store, link):
    store.create_preset(PresetIn(name="Closed", request=DisplayRequest(text="CLOSED", color="red")))
    bridge.handle("preset", b"closed")
    assert payloads(link)[-1] == "AA\x1b b\x1c1CLOSED"


def test_bad_payload_raises(bridge):
    with pytest.raises(Exception):
        bridge.handle("text", b'{"text": "x", "color": "purple"}')
