"""SerialLink: the ONLY code allowed to touch the serial port.

All producers (REST, MQTT, alert timers) call :meth:`SerialLink.submit`, which
enqueues the packet and returns a Future. A single writer thread drains the
queue, so writes never interleave. When the port is missing in ``auto`` mode
the link falls back to a mock that just logs, and keeps trying to reconnect.
"""

from __future__ import annotations

import collections
import logging
import os
import queue
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Callable

from . import protocol
from .config import SerialConfig

log = logging.getLogger(__name__)

try:  # pyserial is optional for pure-mock development
    import serial  # type: ignore
except ImportError:  # pragma: no cover
    serial = None  # type: ignore


@dataclass
class _Job:
    data: bytes
    delay_after: float
    label: str
    chunks: list[bytes] | None = None  # written one by one with chunk_pause between
    chunk_pause: float = 0.0
    future: Future = field(default_factory=Future)


_STOP = object()


class SerialLink:
    def __init__(self, cfg: SerialConfig, *, history: int = 50):
        self.cfg = cfg
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._port = None  # serial.Serial when open
        self._last_attempt = 0.0
        self._last_error: str | None = None
        self._initial_open_done = False
        self._packets_sent = 0
        self._history: collections.deque = collections.deque(maxlen=history)
        self._lock = threading.Lock()  # protects status fields only
        self.on_reconnect: Callable[[], None] | None = None

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if self.cfg.mode != "mock":
            self._try_open(force=True)
        self._initial_open_done = True
        self._thread = threading.Thread(target=self._run, name="alpha-serial", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        if self._thread and self._thread.is_alive():
            self._queue.put(_STOP)
            self._thread.join(timeout)
        self._close()

    # ------------------------------------------------------------------ public
    def submit(
        self,
        data: bytes | list[bytes],
        *,
        delay_after: float | None = None,
        label: str = "",
        chunk_pause: float = 0.0,
    ) -> Future:
        """Queue one packet. ``data`` may be a list of chunks of one packet that
        are written with ``chunk_pause`` seconds between them (picture uploads)."""
        chunks = list(data) if isinstance(data, list) else None
        job = _Job(
            data=b"".join(chunks) if chunks is not None else data,
            delay_after=self.cfg.inter_packet_delay if delay_after is None else delay_after,
            label=label,
            chunks=chunks,
            chunk_pause=chunk_pause,
        )
        if not self._thread or not self._thread.is_alive():
            job.future.set_exception(RuntimeError("serial link not started"))
            return job.future
        self._queue.put(job)
        return job.future

    def flush(self, timeout: float = 10.0) -> bool:
        """Block until everything currently queued has been written (tests/CLI)."""
        marker = self.submit(b"", delay_after=0, label="__flush__")
        try:
            marker.result(timeout)
            return True
        except Exception:
            return False

    @property
    def target(self) -> str:
        """'serial' when writing to the real port, otherwise 'mock'."""
        return "serial" if self._port is not None else "mock"

    def status(self) -> dict:
        with self._lock:
            return {
                "port": self.cfg.port,
                "baudrate": self.cfg.baudrate,
                "mode": self.cfg.mode,
                "target": self.target,
                "connected": self._port is not None,
                "port_present": os.path.exists(self.cfg.port),
                "last_error": self._last_error,
                "queue_depth": self._queue.qsize(),
                "packets_sent": self._packets_sent,
            }

    def history(self) -> list[dict]:
        with self._lock:
            return list(self._history)

    # ---------------------------------------------------------------- internals
    def _try_open(self, force: bool = False) -> bool:
        if self._port is not None:
            return True
        if self.cfg.mode == "mock":
            return False
        now = time.monotonic()
        if not force and now - self._last_attempt < self.cfg.reconnect_interval:
            return False
        self._last_attempt = now
        if serial is None:
            self._last_error = "pyserial not installed"
            return False
        if not os.path.exists(self.cfg.port):
            self._last_error = f"{self.cfg.port} not present"
            return False
        try:
            self._port = serial.Serial(
                port=self.cfg.port,
                baudrate=self.cfg.baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1,
                write_timeout=self.cfg.write_timeout,
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
            )
        except Exception as exc:  # serial.SerialException, PermissionError...
            self._last_error = f"open failed: {exc}"
            log.warning("cannot open %s: %s", self.cfg.port, exc)
            self._port = None
            return False
        self._last_error = None
        log.info("serial port %s open @ %d 8N1", self.cfg.port, self.cfg.baudrate)
        if self._initial_open_done and self.on_reconnect:
            # Port (re)appeared after startup: whatever we sent meanwhile went to
            # the mock, and the sign may have lost power. Re-init it.
            threading.Thread(target=self._safe_reconnect_cb, daemon=True).start()
        return True

    def _safe_reconnect_cb(self) -> None:
        try:
            assert self.on_reconnect
            self.on_reconnect()
        except Exception:  # pragma: no cover
            log.exception("on_reconnect callback failed")

    def _close(self) -> None:
        if self._port is not None:
            try:
                self._port.close()
            except Exception:  # pragma: no cover
                pass
        self._port = None

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is _STOP:
                break
            if job.label == "__flush__":
                job.future.set_result(None)
                continue
            try:
                if job.chunks:
                    for i, chunk in enumerate(job.chunks):
                        if i and job.chunk_pause:
                            time.sleep(job.chunk_pause)
                        target = self._write(chunk)
                else:
                    target = self._write(job.data)
                self._record(job, target, None)
                job.future.set_result(target)
            except Exception as exc:
                self._record(job, "error", str(exc))
                job.future.set_exception(exc)
            if job.delay_after:
                time.sleep(job.delay_after)

    def _write(self, data: bytes) -> str:
        if self.cfg.mode != "mock":
            self._try_open()
        if self._port is not None:
            try:
                # A full-width picture is ~3.3 KB, about 3.4 s on the wire at
                # 9600 baud: give each write the time its size needs, plus margin,
                # so a big packet is not mistaken for a dead port.
                self._port.write_timeout = self.write_timeout_for(len(data))
                self._port.write(data)
                self._port.flush()
                return "serial"
            except Exception as exc:
                log.error("serial write failed: %s", exc)
                with self._lock:
                    self._last_error = f"write failed: {exc}"
                self._close()
                if self.cfg.mode == "serial":
                    raise
                # auto: fall through to mock so the caller isn't blocked
        elif self.cfg.mode == "serial":
            raise ConnectionError(self._last_error or f"{self.cfg.port} unavailable")
        log.debug("MOCK -> %s", protocol.describe(data))
        return "mock"

    def write_timeout_for(self, nbytes: int) -> float:
        """Configured timeout, or 1.5x the packet's wire time + 1 s if longer."""
        wire = nbytes * 10 / max(self.cfg.baudrate, 1)  # 8N1: 10 bits per byte
        return max(self.cfg.write_timeout, wire * 1.5 + 1.0)

    def _record(self, job: _Job, target: str, error: str | None) -> None:
        with self._lock:
            if error is None:
                self._packets_sent += 1
            self._history.append(
                {
                    "ts": time.time(),
                    "label": job.label,
                    "target": target,
                    "bytes": len(job.data),
                    "hex": job.data.hex(" "),
                    "decoded": protocol.describe(job.data),
                    "error": error,
                }
            )
