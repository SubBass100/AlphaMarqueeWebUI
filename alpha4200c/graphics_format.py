"""The ``alpha-anim`` JSON format (version 1) for icons and animations.

Spec for humans and other AIs: docs/animation-format.md. This module is the
reference implementation: ``validate(doc)`` returns a normalized document
(full frames, '.RGA' pixels) or a list of errors that name the exact frame,
row and column. Pure functions, no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import bitmapfont, protocol

FORMAT = "alpha-anim"
VERSION = 1
SIGN_WIDTH, SIGN_HEIGHT = 200, 16
MAX_FRAMES = 64
MAX_DELAY_MS = 60_000
DEFAULT_DELAY_MS = 200
COLOR_NAMES = {
    "off": ".", "black": ".", "none": ".", "transparent": ".",
    "red": "R", "green": "G", "amber": "A", "orange": "A", "yellow": "A",
}
DEFAULT_PALETTE = {".": "off", "R": "red", "G": "green", "A": "amber"}
# Characters generators often use instead of the palette (Y for yellow, the
# sign's own digit codes, lower case, spaces). Accepted with a warning when
# the palette doesn't define them.
FALLBACK_CHARS = {
    "Y": "A", "y": "A", "r": "R", "g": "G", "a": "A",
    " ": ".", "0": ".", "1": "R", "2": "G", "3": "A",
}
FALLBACK_NAMES = {"Y": "yellow", "y": "yellow", " ": "space"}
TEXT_COLORS = {"red", "green", "amber"}
TOP_KEYS = {
    "format", "version", "kind", "name", "width", "height", "x", "y", "palette", "default_delay_ms",
    "repeat", "hold_last_ms", "frames", "sprites", "frames_from_sprites", "text",
}


@dataclass
class Report:
    errors: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fallbacks: set = field(default_factory=set)  # stand-in characters already warned about

    def err(self, path: str, msg: str) -> None:
        if len(self.errors) < 50:
            self.errors.append({"path": path, "message": f"{path}: {msg}" if path else msg})


class FormatError(ValueError):
    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("; ".join(e["message"] for e in errors[:5]))


def _int(rep: Report, path: str, v, lo: int, hi: int, default=None):
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
        rep.err(path, f"must be a whole number, got {v!r}")
        return default
    if not lo <= v <= hi:
        rep.err(path, f"must be between {lo} and {hi}, got {v}")
        return default
    return int(v)


def _palette(rep: Report, pal) -> dict[str, str]:
    if pal is None:
        return {k: COLOR_NAMES[v] for k, v in DEFAULT_PALETTE.items()}
    if not isinstance(pal, dict) or not pal:
        rep.err("palette", "must be an object mapping one character to a colour name")
        return {}
    out = {}
    for ch, name in pal.items():
        if not isinstance(ch, str) or len(ch) != 1:
            rep.err(f"palette[{ch!r}]", "keys must be exactly one character")
            continue
        if not isinstance(name, str) or name.lower() not in COLOR_NAMES:
            rep.err(f"palette[{ch!r}]", f"colour must be one of off, red, green, amber (got {name!r})")
            continue
        out[ch] = COLOR_NAMES[name.lower()]
    return out


def _rows(rep: Report, path: str, rows, pal: dict, width: int | None, height: int | None) -> list[str] | None:
    """Translate rows through the palette, checking sizes. None on error."""
    if not isinstance(rows, list) or not rows or not all(isinstance(r, str) for r in rows):
        rep.err(path, "must be a non-empty list of strings (one string per pixel row)")
        return None
    ok = True
    if height is not None and len(rows) != height:
        rep.err(path, f"has {len(rows)} rows, expected exactly {height} (the document's height)")
        ok = False
    out = []
    for y, row in enumerate(rows):
        if width is not None and len(row) != width:
            rep.err(f"{path}[{y}]", f"row {y} is {len(row)} characters long, expected exactly {width} (the width)")
            ok = False
        for c in set(row):
            if c not in pal and c in FALLBACK_CHARS and c not in rep.fallbacks:
                rep.fallbacks.add(c)
                target = {".": "off", "R": "red", "G": "green", "A": "amber"}[FALLBACK_CHARS[c]]
                label = FALLBACK_NAMES.get(c, repr(c))
                rep.warnings.append(
                    f"character {c!r} ({label}) is not in the palette; read as {target} "
                    f"(write {FALLBACK_CHARS[c]!r} instead)"
                )
        bad = [(x, c) for x, c in enumerate(row) if c not in pal and c not in FALLBACK_CHARS]
        if bad:
            x, c = bad[0]
            more = f" (and {len(bad) - 1} more)" if len(bad) > 1 else ""
            allowed = " ".join(repr(k) for k in pal)
            rep.err(f"{path}[{y}]", f"row {y}, column {x}: character {c!r} is not in the palette "
                                    f"(use one of {allowed}){more}")
            ok = False
        out.append("".join(pal.get(c) or FALLBACK_CHARS.get(c, ".") for c in row))
    return out if ok else None


def validate(doc) -> dict:
    """Return the normalized document, or raise FormatError.

    Normalized: format/version/kind/name/width/height/x/y/default_delay_ms/
    repeat/hold_last_ms, frames [{delay_ms, rows ('.RGA')}], text [...].
    Sprite frames are expanded into full frames (after any plain frames).
    """
    rep = Report()
    if not isinstance(doc, dict):
        raise FormatError([{"path": "", "message": "the document must be a JSON object"}])
    if doc.get("format") != FORMAT:
        rep.err("format", f'must be "{FORMAT}" (got {doc.get("format")!r})')
    if doc.get("version") != VERSION:
        rep.err("version", f"must be {VERSION} (got {doc.get('version')!r})")
    for k in doc:
        if k not in TOP_KEYS:
            rep.warnings.append(f"unknown key {k!r} ignored")
    kind = doc.get("kind", "animation")
    if kind not in ("icon", "animation"):
        rep.err("kind", f'must be "icon" or "animation" (got {kind!r})')
    max_w, max_h = (16, 16) if kind == "icon" else (SIGN_WIDTH, SIGN_HEIGHT)
    width = _int(rep, "width", doc.get("width"), 1, max_w)
    height = _int(rep, "height", doc.get("height"), 1, max_h)
    if "width" not in doc:
        rep.err("width", "is required")
    if "height" not in doc:
        rep.err("height", "is required")
    x = _int(rep, "x", doc.get("x"), 0, SIGN_WIDTH - 1, 0)
    y = _int(rep, "y", doc.get("y"), 0, SIGN_HEIGHT - 1, 0)
    if width and x + width > SIGN_WIDTH:
        rep.err("x", f"x + width = {x + width} is wider than the sign ({SIGN_WIDTH})")
    if height and y + height > SIGN_HEIGHT:
        rep.err("y", f"y + height = {y + height} is taller than the sign ({SIGN_HEIGHT})")
    default_delay = _int(rep, "default_delay_ms", doc.get("default_delay_ms"), 1, MAX_DELAY_MS, DEFAULT_DELAY_MS)
    repeat = _int(rep, "repeat", doc.get("repeat"), 0, 1000, 0)
    hold_last = _int(rep, "hold_last_ms", doc.get("hold_last_ms"), 0, 3_600_000, None)
    pal = _palette(rep, doc.get("palette"))
    name = doc.get("name")
    if name is not None and (not isinstance(name, str) or len(name) > 64):
        rep.err("name", "must be a string of at most 64 characters")

    frames: list[dict] = []
    raw_frames = doc.get("frames", [])
    if not isinstance(raw_frames, list):
        rep.err("frames", "must be a list")
        raw_frames = []
    for i, fr in enumerate(raw_frames):
        p = f"frames[{i}]"
        if not isinstance(fr, dict):
            rep.err(p, 'must be an object like {"delay_ms": 200, "rows": [...]}')
            continue
        delay = _int(rep, f"{p}.delay_ms", fr.get("delay_ms"), 1, MAX_DELAY_MS, default_delay)
        rows = _rows(rep, f"{p}.rows", fr.get("rows"), pal, width, height)
        if rows is not None:
            frames.append({"delay_ms": delay, "rows": rows})

    # sprites: compact form, expanded into full frames
    sprites: dict[str, list[str]] = {}
    raw_sprites = doc.get("sprites") or {}
    if not isinstance(raw_sprites, dict):
        rep.err("sprites", "must be an object mapping a name to a list of rows")
        raw_sprites = {}
    for sname, srows in raw_sprites.items():
        p = f"sprites[{sname!r}]"
        rows = _rows(rep, p, srows, pal, None, None)
        if rows is not None:
            if len({len(r) for r in rows}) != 1:
                rep.err(p, "all rows of a sprite must have the same length")
            else:
                sprites[sname] = rows
    fs = doc.get("frames_from_sprites") or []
    if not isinstance(fs, list):
        rep.err("frames_from_sprites", "must be a list")
        fs = []
    for i, fr in enumerate(fs):
        p = f"frames_from_sprites[{i}]"
        if not isinstance(fr, dict) or not isinstance(fr.get("place", []), list):
            rep.err(p, 'must be an object like {"delay_ms": 100, "place": [{"sprite": "ball", "x": 0, "y": 0}]}')
            continue
        delay = _int(rep, f"{p}.delay_ms", fr.get("delay_ms"), 1, MAX_DELAY_MS, default_delay)
        if not (width and height):
            continue
        canvas = [list("." * width) for _ in range(height)]
        base = fr.get("base")
        if base is not None:
            b = _int(rep, f"{p}.base", base, 0, MAX_FRAMES - 1, None)
            if b is not None:
                if b < len(frames):
                    canvas = [list(r) for r in frames[b]["rows"]]
                else:
                    rep.err(f"{p}.base", f"frame {b} does not exist yet (only {len(frames)} frames before this one)")
        for j, pl in enumerate(fr.get("place", [])):
            pp = f"{p}.place[{j}]"
            if not isinstance(pl, dict):
                rep.err(pp, 'must be an object like {"sprite": "ball", "x": 10, "y": 4}')
                continue
            sp = sprites.get(pl.get("sprite"))
            if sp is None:
                rep.err(f"{pp}.sprite", f"unknown sprite {pl.get('sprite')!r} (defined: {', '.join(sprites) or 'none'})")
                continue
            px = _int(rep, f"{pp}.x", pl.get("x", 0), -SIGN_WIDTH, SIGN_WIDTH, 0)
            py = _int(rep, f"{pp}.y", pl.get("y", 0), -SIGN_HEIGHT, SIGN_HEIGHT, 0)
            for sy, srow in enumerate(sp):
                for sx, c in enumerate(srow):
                    X, Y = px + sx, py + sy
                    if c != "." and 0 <= X < width and 0 <= Y < height:  # off pixels are transparent
                        canvas[Y][X] = c
        frames.append({"delay_ms": delay, "rows": ["".join(r) for r in canvas]})

    if not frames and not rep.errors:
        rep.err("frames", 'needs at least one frame ("frames" or "frames_from_sprites")')
    if len(frames) > MAX_FRAMES:
        rep.err("frames", f"has {len(frames)} frames; the maximum is {MAX_FRAMES}")
    if kind == "icon" and len(frames) > 1:
        rep.err("frames", "an icon has exactly one frame")

    texts = []
    raw_text = doc.get("text") or []
    if not isinstance(raw_text, list):
        rep.err("text", "must be a list")
        raw_text = []
    if kind == "icon" and raw_text:
        rep.err("text", "icons cannot have text layers")
    for i, t in enumerate(raw_text):
        p = f"text[{i}]"
        if not isinstance(t, dict) or not isinstance(t.get("text"), str):
            rep.err(p, 'must be an object with at least {"text": "..."}')
            continue
        mode = t.get("mode", "over")
        if mode not in ("over", "area"):
            rep.err(f"{p}.mode", f'must be "over" (drawn into the pixels) or "area" (sign text beside the picture), got {mode!r}')
            continue
        color = str(t.get("color", "amber")).lower()
        if color not in TEXT_COLORS:
            rep.err(f"{p}.color", f"must be red, green or amber (got {t.get('color')!r})")
            continue
        font = t.get("font", "7high")
        if font not in bitmapfont.FONT_HEIGHTS:
            rep.err(f"{p}.font", f"must be one of {', '.join(bitmapfont.FONT_HEIGHTS)} (got {font!r})")
            continue
        if len(t["text"]) > 64:
            rep.err(f"{p}.text", "is longer than 64 characters")
            continue
        if any(not (32 <= ord(c) <= 126) for c in t["text"]):
            rep.err(f"{p}.text", "may only contain plain ASCII characters")
            continue
        tx = _int(rep, f"{p}.x", t.get("x", 0), -SIGN_WIDTH, SIGN_WIDTH, 0)
        ty = _int(rep, f"{p}.y", t.get("y", 0), -SIGN_HEIGHT, SIGN_HEIGHT, 0)
        texts.append({"text": t["text"], "x": tx, "y": ty, "color": color, "font": font, "mode": mode})
    if len([t for t in texts if t["mode"] == "area"]) > 1:
        rep.err("text", 'at most one "area" text layer (the sign shows it beside the picture)')

    if rep.errors:
        raise FormatError(rep.errors)
    out = {
        "format": FORMAT, "version": VERSION, "kind": kind, "width": width, "height": height,
        "x": x, "y": y, "default_delay_ms": default_delay, "repeat": repeat,
        "frames": frames, "text": texts,
    }
    if name:
        out["name"] = name
    if hold_last is not None:
        out["hold_last_ms"] = hold_last
    out["warnings"] = rep.warnings
    return out


def bake(doc: dict) -> list[list[str]]:
    """Frames of a normalized document with "over" text drawn into them.
    Text x/y are sign coordinates, so they are offset by the picture's x/y."""
    over = [t for t in doc.get("text", []) if t["mode"] == "over"]
    if not over:
        return [list(f["rows"]) for f in doc["frames"]]
    out = []
    for f in doc["frames"]:
        grid = [list(r) for r in f["rows"]]
        for t in over:
            colour = COLOR_NAMES[t["color"]]
            rows = bitmapfont.text_rows(t["text"], t["font"])
            ox, oy = t["x"] - doc.get("x", 0), t["y"] - doc.get("y", 0)
            for ty, row in enumerate(rows):
                for tx, c in enumerate(row):
                    X, Y = ox + tx, oy + ty
                    if c == "#" and 0 <= X < doc["width"] and 0 <= Y < doc["height"]:
                        grid[Y][X] = colour
        out.append(["".join(r) for r in grid])
    return out


def area_text(doc: dict) -> dict | None:
    """The "area" text layer with the side it goes on (left/right of the picture)."""
    for t in doc.get("text", []):
        if t["mode"] == "area":
            side = "right" if t["x"] >= doc.get("x", 0) + doc["width"] else "left"
            return {**t, "side": side}
    return None


def stats(doc: dict, baudrate: int = 9600, wakeup_nuls: int = protocol.MIN_WAKEUP_NULS) -> dict:
    """Upload size/time for all frames (distinct frames are uploaded once)."""
    distinct = {tuple(r) for r in bake(doc)}
    per = protocol.picture_bytes(doc["height"], doc["width"], wakeup_nuls=wakeup_nuls)
    nbytes = per * len(distinct)
    secs = protocol.upload_seconds(nbytes, baudrate, pauses=len(distinct) * (protocol.PICTURE_HEADER_PAUSE + 0.15))
    return {
        "frames": len(doc["frames"]),
        "distinct_frames": len(distinct),
        "bytes": nbytes,
        "upload_seconds": round(secs, 1),
        "cycle_ms": sum(f["delay_ms"] for f in doc["frames"]),
    }


def to_document(name: str | None, kind: str, normalized: dict) -> dict:
    """Export form (default palette, full frames)."""
    out = {
        "format": FORMAT, "version": VERSION, "kind": kind,
        "width": normalized["width"], "height": normalized["height"],
        "palette": dict(DEFAULT_PALETTE),
        "frames": [{"delay_ms": f["delay_ms"], "rows": f["rows"]} if kind == "animation" else {"rows": f["rows"]}
                   for f in normalized["frames"]],
    }
    if name:
        out["name"] = name
    if kind == "animation":
        out.update(x=normalized.get("x", 0), y=normalized.get("y", 0),
                   default_delay_ms=normalized.get("default_delay_ms", DEFAULT_DELAY_MS),
                   repeat=normalized.get("repeat", 0))
        if normalized.get("hold_last_ms") is not None:
            out["hold_last_ms"] = normalized["hold_last_ms"]
        if normalized.get("text"):
            out["text"] = normalized["text"]
    return out
