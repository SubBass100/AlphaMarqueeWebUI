import pytest

from alpha4200c.config import AppConfig, SerialConfig, SignConfig
from alpha4200c.display import DisplayManager
from alpha4200c.presets import Store
from alpha4200c.sign import AlphaSign
from alpha4200c.transport import SerialLink


@pytest.fixture
def cfg(tmp_path):
    return AppConfig(
        serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
        sign=SignConfig(persist_interval=1),
        data_dir=str(tmp_path),
    )


@pytest.fixture
def link(cfg):
    lk = SerialLink(cfg.serial, history=500)
    lk.start()
    yield lk
    lk.stop()


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


@pytest.fixture
def manager(link, cfg, store):
    m = DisplayManager(AlphaSign(link, cfg.sign, cfg.serial), cfg.sign, store)
    yield m
    m.shutdown()


def payloads(link):
    """Decoded command payloads (between STX and EOT) written so far."""
    link.flush()
    out = []
    for h in link.history():
        raw = bytes.fromhex(h["hex"])
        out.append(raw[raw.index(b"\x02") + 1 : -1].decode("ascii"))
    return out
