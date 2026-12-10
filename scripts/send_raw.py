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
  .venv/bin/python scripts/send_raw.py --icon-test               # picture (icon) hardware test, ~40 s
  .venv/bin/python scripts/send_raw.py --icon-test --label a     # same, with a lowercase file label

--icon-test re-allocates the sign memory (wipes it): restart the service after.
"""

from __future__ import annotations

import argparse
import sys
import time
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
    g.add_argument("--icon-test", action="store_true", help="SMALL DOTS PICTURE test (see docstring)")
    ap.add_argument("--label", default="O", help="--icon-test: picture file label (default O)")
    ap.add_argument("--color", default="amber")
    ap.add_argument("--font")
    ap.add_argument("--mode", default="hold")
    ap.add_argument("--no-alloc", action="store_true", help="--live: skip E$")
    ap.add_argument("--no-frame", action="store_true", help="--live: skip writing the TEXT frame")
    a = ap.parse_args()

    link = SerialLink(SerialConfig(port=a.port, baudrate=a.baud, mode="mock" if a.mock else "serial"))
    link.start()
    sign = AlphaSign(link, SignConfig(), link.cfg)

    if a.icon_test:
        rc = icon_test(sign, link, a)
        link.stop()
        return rc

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


# 16x16 test patterns. Quadrants check the pixel codes and orientation:
# top-left RED, top-right GREEN, bottom-left AMBER, bottom-right dark, with an
# amber 1-pixel border. Pattern B swaps red/green and adds a diagonal.
def _quadrants(tl: str, tr: str, bl: str, br: str, diagonal: bool = False) -> list[str]:
    rows = []
    for y in range(16):
        row = ""
        for x in range(16):
            if x in (0, 15) or y in (0, 15):
                c = "A"
            elif diagonal and x == y:
                c = "A"
            elif y < 8:
                c = tl if x < 8 else tr
            else:
                c = bl if x < 8 else br
            row += c
        rows.append(row)
    return rows


PATTERN_A = _quadrants("R", "G", "A", ".")
PATTERN_B = _quadrants("G", "R", "A", ".", diagonal=True)
PATTERN_8 = ["RRRRRRRR", "R......R", "R.GGGG.R", "R.G..G.R", "R.G..G.R", "R.GGGG.R", "R......R", "RRRRRRRR"]


def icon_test(sign: AlphaSign, link: SerialLink, a) -> int:
    from alpha4200c.protocol import FileSpec, call_picture, color_code, font_code, memory_config, text_segment

    lbl, small = a.label, ("P" if a.label != "P" else "Q")

    def step(msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    def send(fut) -> None:
        fut.result(timeout=30)

    def show(body: str) -> None:
        send(sign.write_text([text_segment(body, mode="hold")]))

    step(f"1. allocate TEXT A + 16x16 pictures {lbl} and {small} (wipes the sign)")
    files = [FileSpec("A", "text", 256), FileSpec(lbl, "picture", height=16, width=16),
             FileSpec(small, "picture", height=16, width=16)]
    send(sign.raw(memory_config(files), label="allocate"))
    time.sleep(1.5)
    step("2. upload pattern A (~0.3 s)")
    send(sign.write_picture(lbl, PATTERN_A))
    step("3. show [icon] TEST  -> expect: amber border, RED top-left, GREEN top-right, AMBER bottom-left")
    show(call_picture(lbl) + color_code("amber") + "TEST")
    time.sleep(5)
    step("4. re-upload pattern B (no text write) -> does the sign blank/flicker? expect red/green swapped + diagonal")
    send(sign.write_picture(lbl, PATTERN_B))
    time.sleep(5)
    for font in ("5high", "7high", "10high", "full"):
        step(f"5. font {font}: [icon] TEST [icon]  -> check vertical alignment of text vs icon")
        show(call_picture(lbl) + color_code("amber") + font_code(font) + "TEST" + call_picture(lbl))
        time.sleep(4)
    step(f"6. 8x8 picture uploaded into 16x16 file {small}: [8x8] 7high [8x8]  -> does it show at 8x8?")
    send(sign.write_picture(small, PATTERN_8))
    show(call_picture(small) + color_code("green") + font_code("7high") + "7high" + call_picture(small))
    time.sleep(5)
    step("done. Restart the service (sudo systemctl start alpha4200c) to restore normal operation.")
    if a.mock:
        for h in link.history():
            print(f"[{h['target']:6}] {h['label']:10} {h['decoded']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
