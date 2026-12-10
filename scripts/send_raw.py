#!/usr/bin/env python3
"""Hardware debugging CLI: talk to the sign without the web service.

Stop the service first so the port is free:  sudo systemctl stop alpha4200c

Examples:
  .venv/bin/python scripts/send_raw.py --text "{green}HELLO" --mode rotate
  .venv/bin/python scripts/send_raw.py --live "12:34"           # allocate + frame + string
  .venv/bin/python scripts/send_raw.py --live "12:35" --no-alloc --no-frame   # string only
  .venv/bin/python scripts/send_raw.py --clear
  .venv/bin/python scripts/send_raw.py --payload "AA\\x1b bRAW"  # raw command payload
  .venv/bin/python scripts/send_raw.py --mock --text hi          # print packets, no hardware
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alpha4200c import protocol  # noqa: E402
from alpha4200c.config import SerialConfig, SignConfig  # noqa: E402
from alpha4200c.sign import AlphaSign  # noqa: E402
from alpha4200c.transport import SerialLink  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--mock", action="store_true", help="don't open the port, just print")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--text", help="WRITE TEXT with {tags}")
    g.add_argument("--live", help="zero-flicker STRING update")
    g.add_argument("--clear", action="store_true")
    g.add_argument("--alloc", action="store_true", help="only send the E$ memory configuration")
    g.add_argument("--payload", help="raw command payload (python escapes allowed)")
    ap.add_argument("--color", default="amber")
    ap.add_argument("--font")
    ap.add_argument("--mode", default="hold")
    ap.add_argument("--no-alloc", action="store_true", help="--live: skip E$")
    ap.add_argument("--no-frame", action="store_true", help="--live: skip writing the TEXT frame")
    a = ap.parse_args()

    link = SerialLink(SerialConfig(port=a.port, baudrate=a.baud, mode="mock" if a.mock else "serial"))
    link.start()
    sign = AlphaSign(link, SignConfig(), link.cfg)

    futs = []
    if a.alloc:
        futs.append(sign.allocate())
    elif a.text is not None:
        body = protocol.color_code(a.color) + protocol.font_code(a.font) + protocol.translate_tags(a.text)
        futs.append(sign.write_text([protocol.text_segment(body, mode=a.mode)]))
    elif a.live is not None:
        if not a.no_alloc:
            futs.append(sign.allocate())
        futs.append(sign.write_string("1", protocol.strip_tags(a.live)))
        if not a.no_frame:
            frame = protocol.color_code(a.color) + protocol.font_code(a.font) + protocol.call_string("1")
            futs.append(sign.write_text([protocol.text_segment(frame, mode=a.mode)]))
    elif a.clear:
        futs.append(sign.write_text([protocol.text_segment(" ", mode="hold")]))
    elif a.payload is not None:
        futs.append(sign.raw(a.payload.encode("latin-1").decode("unicode_escape")))

    rc = 0
    for f in futs:
        try:
            f.result(timeout=15)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            rc = 1
    for h in link.history():
        print(f"[{h['target']:6}] {h['label']:10} {h['decoded']}")
        print(f"          hex: {h['hex']}")
    link.stop()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
