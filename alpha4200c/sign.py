"""AlphaSign: high-level protocol commands sent through a SerialLink."""

from __future__ import annotations

from concurrent.futures import Future

from . import protocol
from .config import SerialConfig, SignConfig
from .transport import SerialLink

TEXT_LABEL = "A"
STRING_LABELS = ("1", "2")


class AlphaSign:
    def __init__(self, link: SerialLink, sign_cfg: SignConfig, serial_cfg: SerialConfig):
        self.link = link
        self.cfg = sign_cfg
        self.serial_cfg = serial_cfg

    def _send(self, payload: str, *, label: str, delay_after: float | None = None) -> Future:
        packet = protocol.frame(
            payload,
            type_code=self.cfg.type_code,
            address=self.cfg.address,
            wakeup_nuls=self.serial_cfg.wakeup_nuls,
        )
        return self.link.submit(packet, delay_after=delay_after, label=label)

    def allocate(self) -> Future:
        """E$: TEXT 'A' + STRING '1','2'. Wipes all sign files."""
        files = [protocol.FileSpec(TEXT_LABEL, "text", self.cfg.text_file_size)]
        files += [protocol.FileSpec(lbl, "string", self.cfg.string_size) for lbl in STRING_LABELS]
        return self._send(
            protocol.memory_config(files), label="allocate", delay_after=self.serial_cfg.allocate_delay
        )

    def write_text(self, segments: list[str], *, label: str = TEXT_LABEL) -> Future:
        payload = protocol.write_text(label, segments)
        body_len = len(payload) - 2
        if body_len > self.cfg.text_file_size:
            raise protocol.ProtocolError(
                f"text is {body_len} bytes, exceeds text_file_size={self.cfg.text_file_size}"
            )
        return self._send(payload, label=f"text {label}")

    def write_string(self, label: str, text: str) -> Future:
        text = text[: self.cfg.string_size]
        return self._send(protocol.write_string(label, text), label=f"string {label}")

    def raw(self, payload: str, *, label: str = "raw") -> Future:
        return self._send(payload, label=label)
