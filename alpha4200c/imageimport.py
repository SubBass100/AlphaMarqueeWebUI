"""GIF/PNG -> alpha-anim frames (Pillow). Pure: bytes in, document out.

Each source frame is composited on black, scaled into the target area
(fit / fill / stretch, then an extra scale and x/y offset), and every pixel
is mapped to the sign's palette: dark pixels (brightness below a threshold)
are off, grey/white ones amber, the rest go to the nearest hue of red
(0 deg), amber (40 deg) or green (120 deg). GIF frame delays are kept;
consecutive identical frames are merged (their delays add up), which saves
picture files on the sign.
"""

from __future__ import annotations

import base64
import colorsys
import io
from dataclasses import dataclass

from PIL import Image, ImageSequence, UnidentifiedImageError

from . import graphics_format as gf

MAX_SOURCE_PIXELS = 4_000_000  # per frame; refuses decompression bombs early
HUES = ((0.0, "R"), (40.0, "A"), (120.0, "G"))


class ImageImportError(ValueError):
    pass


@dataclass
class Options:
    width: int = gf.SIGN_WIDTH
    height: int = gf.SIGN_HEIGHT
    fit: str = "fit"  # fit | fill | stretch
    scale: float = 1.0
    offset_x: int = 0
    offset_y: int = 0
    threshold: int = 60  # 0..255: brightness below this is off
    invert: bool = False
    max_frames: int = 64


def decode_base64(data: str) -> bytes:
    """Plain base64 or a data: URL."""
    if data.startswith("data:"):
        data = data.split(",", 1)[-1]
    try:
        return base64.b64decode(data, validate=False)
    except (ValueError, TypeError) as exc:
        raise ImageImportError(f"not valid base64: {exc}") from exc


def pixel_char(r: int, g: int, b: int, threshold: int, invert: bool) -> str:
    if invert:
        r, g, b = 255 - r, 255 - g, 255 - b
    if max(r, g, b) < threshold:
        return "."
    h, s, _ = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    if s < 0.25:
        return "A"  # grey/white: the sign's brightest mix
    deg = h * 360
    return min(HUES, key=lambda hc: min(abs(deg - hc[0]), 360 - abs(deg - hc[0])))[1]


def _place(frame: Image.Image, o: Options) -> Image.Image:
    sw, sh = frame.size
    if o.fit == "stretch":
        sx, sy = o.width / sw, o.height / sh
    else:
        s = (min if o.fit == "fit" else max)(o.width / sw, o.height / sh)
        sx = sy = s
    nw, nh = max(1, round(sw * sx * o.scale)), max(1, round(sh * sy * o.scale))
    upscale = nw >= sw and nh >= sh
    img = frame.resize((nw, nh), Image.NEAREST if upscale else Image.BOX)
    canvas = Image.new("RGB", (o.width, o.height), (0, 0, 0))
    canvas.paste(img, ((o.width - nw) // 2 + o.offset_x, (o.height - nh) // 2 + o.offset_y))
    return canvas


def convert(raw: bytes, o: Options) -> tuple[list[dict], list[str]]:
    """Frames [{delay_ms, rows}] and warnings."""
    if o.fit not in ("fit", "fill", "stretch"):
        raise ImageImportError('fit must be "fit", "fill" or "stretch"')
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageImportError("not a GIF/PNG/JPEG image Pillow can read") from exc
    if im.size[0] * im.size[1] > MAX_SOURCE_PIXELS:
        raise ImageImportError(f"image is {im.size[0]}x{im.size[1]}; too large (max {MAX_SOURCE_PIXELS} pixels)")
    warnings: list[str] = []
    frames: list[dict] = []
    total = getattr(im, "n_frames", 1)
    for i, fr in enumerate(ImageSequence.Iterator(im)):
        if i >= o.max_frames:
            warnings.append(f"the image has {total} frames; only the first {o.max_frames} were used")
            break
        delay = int(fr.info.get("duration") or im.info.get("duration") or 100)
        delay = max(20, min(600_000, delay))  # browsers treat 0-10 ms GIF delays as ~100 ms
        rgba = fr.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (0, 0, 0))
        flat.paste(rgba, mask=rgba.split()[3])
        placed = _place(flat, o)
        px = placed.load()
        rows = [
            "".join(pixel_char(*px[x, y], o.threshold, o.invert) for x in range(o.width))
            for y in range(o.height)
        ]
        if frames and frames[-1]["rows"] == rows:
            frames[-1]["delay_ms"] = min(600_000, frames[-1]["delay_ms"] + delay)
        else:
            frames.append({"delay_ms": delay, "rows": rows})
    if total > 1 and len(frames) < min(total, o.max_frames):
        warnings.append(f"{min(total, o.max_frames) - len(frames)} frame(s) looked the same as the one before "
                        "on the sign and were merged")
    return frames, warnings


def to_document(raw: bytes, o: Options, *, kind: str = "animation", x: int = 0, y: int = 0,
                name: str | None = None, repeat: int = 0) -> tuple[dict, list[str]]:
    frames, warnings = convert(raw, o)
    doc: dict = {"format": gf.FORMAT, "version": gf.VERSION, "kind": kind,
                 "width": o.width, "height": o.height, "frames": frames}
    if kind == "animation":
        doc.update(x=x, y=y, repeat=repeat)
    else:
        doc["frames"] = [{"rows": frames[0]["rows"]}]
        if len(frames) > 1:
            warnings.append("icons have one frame: only the first was used")
    if name:
        doc["name"] = name
    return doc, warnings
