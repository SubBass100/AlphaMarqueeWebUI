"""MQTT bridge (paho-mqtt >= 2.0).

Subscribes (payload = plain text or JSON):
  <base>/text    plain text, or a DisplayRequest JSON (pages, colour, mode...)
  <base>/live    plain text -> zero-flicker STRING update (keeps current frame),
                 or JSON {"text": ..., "text2": ..., "color": ...}
  <base>/alert   plain text (default duration) or AlertRequest JSON
  <base>/clear   any payload
  <base>/preset  preset id or name
  <base>/playlist  saved playlist id or name (or JSON {"id": ...} / {"name": ...})
Publishes:
  <base>/status        retained JSON snapshot on every change
  <base>/availability  retained "online" / "offline" (LWT)
"""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Callable

from pydantic import ValidationError

from .config import MqttConfig
from .display import DisplayManager
from .models import AlertRequest, DisplayRequest

log = logging.getLogger(__name__)

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover
    mqtt = None  # type: ignore


class MqttBridge:
    TOPICS = ("text", "live", "alert", "clear", "preset", "playlist")

    def __init__(self, cfg: MqttConfig, manager: DisplayManager, store, status_fn: Callable[[], dict]):
        self.cfg = cfg
        self.manager = manager
        self.store = store
        self.status_fn = status_fn
        self.base = cfg.base_topic.rstrip("/")
        self.client = None
        self.connected = False
        self.last_error: str | None = None
        self.messages_received = 0
        self._lock = threading.Lock()

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if not self.cfg.enabled:
            return
        if mqtt is None:
            self.last_error = "paho-mqtt not installed"
            log.error(self.last_error)
            return
        client_id = self.cfg.client_id or f"alpha4200c-{socket.gethostname()}"
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        if self.cfg.username:
            c.username_pw_set(self.cfg.username, self.cfg.password)
        if self.cfg.tls:
            c.tls_set()
        c.will_set(f"{self.base}/availability", "offline", qos=1, retain=True)
        c.reconnect_delay_set(min_delay=1, max_delay=60)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        self.client = c
        try:
            c.connect_async(self.cfg.host, self.cfg.port, keepalive=self.cfg.keepalive)
            c.loop_start()
            log.info("MQTT connecting to %s:%s base=%s", self.cfg.host, self.cfg.port, self.base)
        except Exception as exc:
            self.last_error = str(exc)
            log.error("MQTT start failed: %s", exc)

    def stop(self) -> None:
        if self.client is None:
            return
        try:
            if self.connected:
                self.client.publish(f"{self.base}/availability", "offline", qos=1, retain=True).wait_for_publish(2)
            self.client.disconnect()
            self.client.loop_stop()
        except Exception:  # pragma: no cover
            pass

    def status(self) -> dict:
        return {
            "enabled": self.cfg.enabled,
            "connected": self.connected,
            "host": self.cfg.host,
            "port": self.cfg.port,
            "base_topic": self.base,
            "last_error": self.last_error,
            "messages_received": self.messages_received,
        }

    def publish_status(self) -> None:
        if not (self.client and self.connected):
            return
        try:
            payload = json.dumps(self.status_fn(), default=str)
            self.client.publish(f"{self.base}/status", payload, qos=0, retain=True)
        except Exception:  # pragma: no cover
            log.exception("publish status failed")

    # ------------------------------------------------------------ callbacks
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            self.connected = False
            self.last_error = f"connect refused: {reason_code}"
            log.warning("MQTT %s", self.last_error)
            return
        self.connected = True
        self.last_error = None
        for t in self.TOPICS:
            client.subscribe(f"{self.base}/{t}", qos=1)
        client.publish(f"{self.base}/availability", "online", qos=1, retain=True)
        log.info("MQTT connected, subscribed to %s/{%s}", self.base, ",".join(self.TOPICS))
        self.publish_status()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        if reason_code is not None and reason_code.value != 0:
            self.last_error = f"disconnected: {reason_code}"
            log.warning("MQTT %s (will retry)", self.last_error)

    def _on_message(self, client, userdata, msg):
        self.messages_received += 1
        topic = msg.topic[len(self.base) + 1 :] if msg.topic.startswith(self.base + "/") else msg.topic
        try:
            self.handle(topic, msg.payload)
        except (ValidationError, ValueError) as exc:
            reason = (
                "; ".join(e["msg"] for e in exc.errors()) if isinstance(exc, ValidationError) else str(exc)
            )
            log.warning("MQTT %s rejected: %s", msg.topic, reason)
            self.last_error = f"{topic}: {reason}"
        except Exception:
            log.exception("MQTT handler for %s failed", msg.topic)

    # ------------------------------------------------------------ dispatch
    @staticmethod
    def _parse(payload: bytes):
        text = payload.decode("utf-8", errors="replace").strip()
        if text.startswith("{"):
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                pass
        return text

    def handle(self, topic: str, payload: bytes) -> None:
        """Dispatch one message. Separate from paho so it is unit-testable."""
        data = self._parse(payload)
        src = "mqtt"
        if topic == "text":
            req = DisplayRequest.model_validate(data) if isinstance(data, dict) else DisplayRequest(text=data)
            self.manager.show(req, source=src)
        elif topic == "live":
            if isinstance(data, dict):
                req = DisplayRequest.model_validate({**data, "live": True})
            else:
                req = DisplayRequest(text=data, live=True)
            self.manager.show(req, source=src)
        elif topic == "alert":
            req = AlertRequest.model_validate(data) if isinstance(data, dict) else AlertRequest(text=data)
            self.manager.alert(req, source=src)
        elif topic == "clear":
            self.manager.clear(source=src)
        elif topic == "preset":
            key = str(data.get("id") or data.get("name")) if isinstance(data, dict) else data
            preset = self.store.find_preset(key)
            if not preset:
                raise ValueError(f"no preset {key!r}")
            self.manager.show(preset.request, source=f"mqtt preset:{preset.name}")
        elif topic == "playlist":
            key = str(data.get("id") or data.get("name")) if isinstance(data, dict) else data
            pl = self.store.find_graphic("playlist", key)
            if not pl:
                raise ValueError(f"no saved playlist {key!r}")
            self.manager.show(DisplayRequest(pages=pl["data"]["pages"]), source=f"mqtt playlist:{pl['name']}")
        else:
            log.debug("ignoring topic %s", topic)
