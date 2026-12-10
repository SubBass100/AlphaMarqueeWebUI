"""Byte-exact tests for SMALL DOTS PICTURE support (Step 0)."""

import time

import pytest

from alpha4200c import protocol
from alpha4200c.config import SerialConfig, SignConfig
from alpha4200c.protocol import FileSpec, ProtocolError
from alpha4200c.sign import AlphaSign
from alpha4200c.transport import SerialLink

from .conftest import payloads


def test_picture_memory_entry():
    assert protocol.memory_config([FileSpec("O", "picture", height=16, width=16)]) == "E$ODL10102000"
    assert protocol.memory_config([FileSpec("a", "picture", height=16, width=200)]) == "E$aDL10C82000"
    with pytest.raises(ProtocolError):
        protocol.memory_config([FileSpec("O", "picture", height=32, width=16)])


def test_write_picture_header_and_rows():
    head, data = protocol.write_picture("O", ["R.G", "A.."])
    assert head == "IO0203"
    assert data == "102\r300\r"


def test_write_picture_validates_rows():
    with pytest.raises(ProtocolError, match="row 1 is 2 pixels"):
        protocol.write_picture("O", ["RRR", "RR"])
    with pytest.raises(ProtocolError, match="invalid pixel"):
        protocol.write_picture("O", ["RX"])
    with pytest.raises(ProtocolError):
        protocol.write_picture("O", ["R"] * 32)


def test_call_picture():
    assert protocol.call_picture("O") == "\x14O"
    with pytest.raises(ProtocolError):
        protocol.call_picture("0")  # priority label is not a valid file label here


def test_frame_parts_join_to_frame():
    parts = protocol.frame_parts(["IO0101", "1\r"])
    assert b"".join(parts) == protocol.frame("IO01011\r")
    assert parts[0].endswith(b"\x02IO0101") and parts[1] == b"1\r\x04"


def test_upload_estimate():
    n = protocol.picture_bytes(16, 16)
    assert n == 5 + 1 + 3 + 1 + 6 + 16 * 17 + 1
    assert 0.29 < protocol.upload_seconds(n) < 0.31  # ~0.3 s for a 16x16 icon at 9600 baud
    assert 3.3 < protocol.upload_seconds(protocol.picture_bytes(16, 200)) < 3.5


def test_sign_sends_picture_in_two_chunks_with_pause():
    link = SerialLink(SerialConfig(mode="mock", inter_packet_delay=0), history=10)
    link.start()
    try:
        sign = AlphaSign(link, SignConfig(), link.cfg)
        t0 = time.monotonic()
        sign.write_picture("O", ["RG"]).result(5)
        assert time.monotonic() - t0 >= protocol.PICTURE_HEADER_PAUSE
        assert payloads(link) == ["IO0102\x31\x32\r"]
    finally:
        link.stop()


def _alloc(**kw):
    link = SerialLink(SerialConfig(mode="mock"), history=1)
    return protocol.memory_config(AlphaSign(link, SignConfig(**kw), link.cfg).memory_files())


def test_pools_zero_reproduce_previous_allocation():
    pool = "".join(f"{lbl}BL00400000" for lbl in "3456789B")
    assert _alloc(icon_pool_size=0, anim_pool_size=0) == "E$AAU0400FF001BL004000002BL00400000" + pool


def test_icon_and_anim_pools_allocated():
    out = _alloc(string_pool_size=0, icon_pool_size=2, anim_pool_size=3, anim_frame_width=100, anim_frame_height=16)
    assert out == ("E$AAU0400FF001BL004000002BL00400000"
                   "ODL10102000PDL10102000" "QDL10642000RDL10642000SDL10642000")


def test_pool_total_limited():
    with pytest.raises(ValueError):
        SignConfig(icon_pool_size=20, anim_pool_size=20)
