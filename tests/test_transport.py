"""SerialLink against a real pseudo-terminal (no sign needed)."""

import os
import pty
import threading
import time

from alpha4200c.config import SerialConfig
from alpha4200c.transport import SerialLink


def _read_all(fd, timeout=1.0):
    os.set_blocking(fd, False)
    buf, end = b"", time.time() + timeout
    while time.time() < end:
        try:
            buf += os.read(fd, 4096)
        except BlockingIOError:
            time.sleep(0.02)
    return buf


def test_writes_reach_port_in_order(tmp_path):
    master, slave = pty.openpty()
    link = SerialLink(SerialConfig(port=os.ttyname(slave), mode="serial", inter_packet_delay=0))
    link.start()
    try:
        # hammer from several threads; every packet must arrive whole
        packets = [bytes([65 + i]) * 20 for i in range(10)]
        threads = [threading.Thread(target=lambda p=p: link.submit(p).result(5)) for p in packets]
        [t.start() for t in threads]
        [t.join() for t in threads]
        data = _read_all(master)
        assert len(data) == 200
        chunks = [data[i : i + 20] for i in range(0, 200, 20)]
        assert sorted(chunks) == sorted(packets)  # no interleaving
        assert link.status()["target"] == "serial"
    finally:
        link.stop()


def test_auto_mode_falls_back_then_reconnects(tmp_path):
    port = tmp_path / "ttyFAKE"
    link = SerialLink(SerialConfig(port=str(port), mode="auto", inter_packet_delay=0, reconnect_interval=0.1))
    reconnected = threading.Event()
    link.on_reconnect = reconnected.set
    link.start()
    try:
        assert link.submit(b"x").result(2) == "mock"
        master, slave = pty.openpty()
        port.symlink_to(os.ttyname(slave))
        time.sleep(0.15)
        assert link.submit(b"hello").result(2) == "serial"
        assert reconnected.wait(2)
        assert _read_all(master, 0.3) == b"hello"
    finally:
        link.stop()


def test_serial_mode_fails_when_absent(tmp_path):
    link = SerialLink(SerialConfig(port=str(tmp_path / "nope"), mode="serial"))
    link.start()
    try:
        fut = link.submit(b"x")
        try:
            fut.result(2)
            raise AssertionError("expected failure")
        except ConnectionError:
            pass
        assert link.history()[-1]["error"]
    finally:
        link.stop()


def test_config_env_override(monkeypatch, tmp_path):
    from alpha4200c.config import load_config

    cfg_file = tmp_path / "c.yaml"
    cfg_file.write_text("serial:\n  port: /dev/fromyaml\nmqtt:\n  host: yamlhost\n")
    monkeypatch.setenv("ALPHA_MQTT_HOST", "envhost")
    monkeypatch.setenv("ALPHA_MQTT_ENABLED", "true")
    monkeypatch.setenv("ALPHA_WEB_PORT", "9000")
    monkeypatch.chdir(tmp_path)  # no stray .env
    cfg = load_config(cfg_file)
    assert cfg.serial.port == "/dev/fromyaml"
    assert cfg.mqtt.host == "envhost" and cfg.mqtt.enabled is True
    assert cfg.web.port == 9000


def test_big_packet_gets_a_long_enough_write_timeout(tmp_path, monkeypatch):
    """A full-width picture (~3.3 KB, ~3.4 s at 9600 baud) used to hit the 3 s
    write timeout, so the link dropped to mock and re-initialised the sign."""
    import alpha4200c.transport as tr

    class FakePort:
        def __init__(self, **kw):
            self.write_timeout = kw["write_timeout"]
            self.baud = kw["baudrate"]
            self.written = []

        def write(self, data):
            if len(data) * 10 / self.baud > self.write_timeout:
                raise tr.serial.SerialTimeoutException("Write timeout")
            self.written.append(data)

        def flush(self):
            pass

        def close(self):
            pass

    dev = tmp_path / "ttyFAKE"
    dev.write_text("")
    monkeypatch.setattr(tr.serial, "Serial", FakePort)
    link = SerialLink(SerialConfig(mode="auto", port=str(dev), inter_packet_delay=0))
    link.start()
    try:
        big = b"I" + b"0" * 3400
        assert link.submit(big).result(timeout=5) == "serial"
        assert link.submit(b"small").result(timeout=5) == "serial"
        assert link.status()["last_error"] is None
        assert link.write_timeout_for(10) == 3.0  # small packets keep the configured timeout
    finally:
        link.stop()
