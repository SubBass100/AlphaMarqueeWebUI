"""Alpha Sign Communications Protocol: pure helpers, no I/O.

Everything that turns intent into bytes lives here, so it can be tested
byte-for-byte without a sign attached. The code tables below are the single
source of truth for the API, tag parser and dashboard (see CLAUDE.md).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# --------------------------------------------------------------------------
# Framing bytes
# --------------------------------------------------------------------------
NUL = b"\x00"
SOH = b"\x01"
STX = b"\x02"
ETX = b"\x03"
EOT = b"\x04"
ESC = "\x1b"

MIN_WAKEUP_NULS = 5

TYPE_ALL_SIGNS = "Z"
ADDRESS_BROADCAST = "00"

# Command codes
CMD_WRITE_TEXT = "A"
CMD_WRITE_SPECIAL = "E"
CMD_WRITE_STRING = "G"
CMD_WRITE_SMALL_DOTS = "I"  # SMALL DOTS PICTURE (unverified on this unit)

# Special-function codes (after "E")
SPECIAL_MEMORY_CONFIG = "$"

# In-text control codes
CALL_STRING = "\x10"
CALL_SMALL_DOTS = "\x14"  # + label: show a SMALL DOTS PICTURE inline (unverified)
CALL_TIME = "\x13"
NEWLINE = "\x0d"
NEW_PAGE = "\x0c"
NO_HOLD_SPEED = "\x09"
SPEEDS = {1: "\x15", 2: "\x16", 3: "\x17", 4: "\x18", 5: "\x19"}
FLASH_ON = "\x071"
FLASH_OFF = "\x070"
WIDE_ON = "\x12"
WIDE_OFF = "\x11"
COLOR_PREFIX = "\x1c"
FONT_PREFIX = "\x1a"

MAX_STRING_SIZE = 125  # protocol limit for STRING files

# Valid file labels: TEXT/STRING labels are printable 0x20..0x75 except "0"
# (priority file) and "?" (reserved) for allocation purposes.
_LABEL_RE = re.compile(r"^[\x21-\x2f\x31-\x3e\x40-\x75]$")


# --------------------------------------------------------------------------
# Code tables (single source of truth)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ColorDef:
    code: str
    label: str
    css: str  # used by the LED preview


@dataclass(frozen=True)
class FontDef:
    code: str
    label: str
    height: int  # pixel rows, used by the LED preview
    wide: bool = False


@dataclass(frozen=True)
class ModeDef:
    code: str
    label: str


COLORS: dict[str, ColorDef] = {
    "red": ColorDef("1", "Red", "#ff2a14"),
    "green": ColorDef("2", "Green", "#2bff3a"),
    "amber": ColorDef("3", "Amber", "#ffa000"),
    "dimred": ColorDef("4", "Dim red", "#9a1a0c"),
    "dimgreen": ColorDef("5", "Dim green", "#1a9a24"),
    "brown": ColorDef("6", "Brown", "#a85a12"),
    "orange": ColorDef("7", "Orange", "#ff6a00"),
    "yellow": ColorDef("8", "Yellow", "#ffe21a"),
    "rainbow": ColorDef("9", "Rainbow 1", "rainbow"),
    "rainbow2": ColorDef("A", "Rainbow 2", "rainbow2"),
    "mix": ColorDef("B", "Color mix", "mix"),
    "autocolor": ColorDef("C", "Autocolor", "#ffa000"),
}

FONTS: dict[str, FontDef] = {
    "5high": FontDef("1", "5 high", 5),
    "5stroke": FontDef("2", "5 stroke", 5),
    "7high": FontDef("3", "7 high", 7),
    "7stroke": FontDef("4", "7 stroke", 7),
    "7fancy": FontDef("5", "7 high fancy", 7),
    "10high": FontDef("6", "10 high", 10),
    "7shadow": FontDef("7", "7 shadow", 7),
    "fullfancy": FontDef("8", "Full height fancy", 16),
    "full": FontDef("9", "Full height", 16),
    "7shadowfancy": FontDef(":", "7 shadow fancy", 7),
    "5wide": FontDef(";", "5 wide", 5, wide=True),
    "7wide": FontDef("<", "7 wide", 7, wide=True),
    "7fancywide": FontDef("=", "7 fancy wide", 7, wide=True),
    "5widestroke": FontDef(">", "5 wide stroke", 5, wide=True),
}

MODES: dict[str, ModeDef] = {
    "rotate": ModeDef("a", "Rotate"),
    "hold": ModeDef("b", "Hold"),
    "flash": ModeDef("c", "Flash"),
    "roll_up": ModeDef("e", "Roll up"),
    "roll_down": ModeDef("f", "Roll down"),
    "roll_left": ModeDef("g", "Roll left"),
    "roll_right": ModeDef("h", "Roll right"),
    "wipe_up": ModeDef("i", "Wipe up"),
    "wipe_down": ModeDef("j", "Wipe down"),
    "wipe_left": ModeDef("k", "Wipe left"),
    "wipe_right": ModeDef("l", "Wipe right"),
    "scroll": ModeDef("m", "Scroll"),
    "special": ModeDef("n", "Special effect"),
    "automode": ModeDef("o", "Automode"),
    "roll_in": ModeDef("p", "Roll in"),
    "roll_out": ModeDef("q", "Roll out"),
    "wipe_in": ModeDef("r", "Wipe in"),
    "wipe_out": ModeDef("s", "Wipe out"),
    "compressed_rotate": ModeDef("t", "Compressed rotate"),
    "explode": ModeDef("u", "Explode"),
    "clock": ModeDef("v", "Clock"),
}

SPECIAL_MODES: dict[str, ModeDef] = {
    "twinkle": ModeDef("0", "Twinkle"),
    "sparkle": ModeDef("1", "Sparkle"),
    "snow": ModeDef("2", "Snow"),
    "interlock": ModeDef("3", "Interlock"),
    "switch": ModeDef("4", "Switch"),
    "slide": ModeDef("5", "Slide"),
    "spray": ModeDef("6", "Spray"),
    "starburst": ModeDef("7", "Starburst"),
    "welcome": ModeDef("8", "Welcome"),
    "slot_machine": ModeDef("9", "Slot machine"),
    "news_flash": ModeDef("A", "News flash"),
    "trumpet": ModeDef("B", "Trumpet"),
    "cycle_colors": ModeDef("C", "Cycle colors"),
    "thank_you": ModeDef("S", "Thank you"),
    "no_smoking": ModeDef("U", "No smoking"),
    "dont_drink_drive": ModeDef("V", "Don't drink & drive"),
    "running_animal": ModeDef("W", "Running animal"),
    "fireworks": ModeDef("X", "Fireworks"),
    "turbo_car": ModeDef("Y", "Turbo car"),
    "cherry_bomb": ModeDef("Z", "Cherry bomb"),
}

# Modes that are a continuous effect rather than an entrance: there is nothing
# to "play once", so these pages always loop (Page.repeat is ignored).
CONTINUOUS_MODES = {"rotate", "compressed_rotate", "automode", "clock", "roll_out", "wipe_out"}
CONTINUOUS_SPECIALS = {
    "twinkle", "cycle_colors", "welcome", "slot_machine", "news_flash", "trumpet", "thank_you",
    "no_smoking", "dont_drink_drive", "running_animal", "fireworks", "turbo_car", "cherry_bomb",
}


POSITIONS: dict[str, str] = {
    "middle": " ",
    "top": '"',
    "bottom": "&",
    "fill": "0",
    "left": "1",
    "right": "2",
}


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------
class ProtocolError(ValueError):
    """Raised for invalid names, labels or sizes."""


def color_code(name: str | None) -> str:
    if not name:
        return ""
    try:
        return COLOR_PREFIX + COLORS[name].code
    except KeyError as exc:
        raise ProtocolError(f"unknown color {name!r}; valid: {', '.join(COLORS)}") from exc


def font_code(name: str | None) -> str:
    if not name:
        return ""
    try:
        return FONT_PREFIX + FONTS[name].code
    except KeyError as exc:
        raise ProtocolError(f"unknown font {name!r}; valid: {', '.join(FONTS)}") from exc


def mode_code(name: str, special: str | None = None) -> str:
    try:
        code = MODES[name].code
    except KeyError as exc:
        raise ProtocolError(f"unknown mode {name!r}; valid: {', '.join(MODES)}") from exc
    if name == "special":
        if not special:
            raise ProtocolError("mode 'special' requires a special effect name")
        try:
            code += SPECIAL_MODES[special].code
        except KeyError as exc:
            raise ProtocolError(
                f"unknown special {special!r}; valid: {', '.join(SPECIAL_MODES)}"
            ) from exc
    return code


def position_code(name: str) -> str:
    try:
        return POSITIONS[name]
    except KeyError as exc:
        raise ProtocolError(f"unknown position {name!r}; valid: {', '.join(POSITIONS)}") from exc


def check_label(label: str) -> str:
    if not _LABEL_RE.match(label):
        raise ProtocolError(f"invalid file label {label!r}")
    return label


# --------------------------------------------------------------------------
# Text sanitising and markup tags
# --------------------------------------------------------------------------
def sanitize(text: str) -> str:
    """Reduce arbitrary user text to printable ASCII (0x20..0x7E).

    Accents are folded (é -> e); anything else non-printable is dropped. This
    guarantees user input can never inject framing or command bytes.
    """
    folded = unicodedata.normalize("NFKD", text)
    out = []
    for ch in folded:
        if ch in "\r\n\t":
            out.append(" ")
        elif " " <= ch <= "~":
            out.append(ch)
    return "".join(out)


_TAG_RE = re.compile(r"\{\{|\{([A-Za-z0-9_/]+)(?::([A-Za-z0-9_]+))?\}")


def _tag_code(name: str, arg: str | None) -> str | None:
    """Return control code for a tag, or None if the tag is unknown."""
    name = name.lower()
    if arg is not None:
        arg = arg.lower()
        if name == "color" and arg in COLORS:
            return color_code(arg)
        if name == "font" and arg in FONTS:
            return font_code(arg)
        if name == "speed" and arg.isdigit() and int(arg) in SPEEDS:
            return SPEEDS[int(arg)]
        if name == "string":
            try:
                return CALL_STRING + check_label(arg.upper() if arg.isalpha() else arg)
            except ProtocolError:
                return None
        return None
    if name in COLORS:
        return color_code(name)
    if name in FONTS:
        return font_code(name)
    return {
        "nohold": NO_HOLD_SPEED,
        "flash": FLASH_ON,
        "/flash": FLASH_OFF,
        "wide": WIDE_ON,
        "/wide": WIDE_OFF,
        "nl": NEWLINE,
        "page": NEW_PAGE,
        "time": CALL_TIME,
    }.get(name)


def translate_tags(text: str) -> str:
    """Sanitise user text, then expand ``{tags}`` into Alpha control codes."""
    clean = sanitize(text)

    def repl(m: re.Match[str]) -> str:
        if m.group(0) == "{{":
            return "{"
        code = _tag_code(m.group(1), m.group(2))
        return m.group(0) if code is None else code

    return _TAG_RE.sub(repl, clean)


def strip_tags(text: str) -> str:
    """Sanitise and remove known ``{tags}`` (for STRING files, plain ASCII only)."""
    clean = sanitize(text)

    def repl(m: re.Match[str]) -> str:
        if m.group(0) == "{{":
            return "{"
        return "" if _tag_code(m.group(1), m.group(2)) is not None else m.group(0)

    return _TAG_RE.sub(repl, clean)


def style_runs(text: str, color: str | None, font: str | None) -> list[tuple[str | None, str | None, str]] | None:
    """Split user text into (color, font, literal text) runs at {color}/{font} tags.

    Used for seamless STRING rotations: the colour/font codes go into the TEXT
    frame and only the literal text goes into STRING files. Returns None if the
    text uses any other control tag ({flash}, {wide}, {time}, {nl}, ...), which
    can't be expressed that way. "{{" is kept as-is (resolved later). Unknown
    tags, including dynamic tokens like {date}, stay in the text.
    """
    clean = sanitize(text)
    runs: list[list] = []
    cur_color, cur_font = color, font
    buf: list[str] = []

    def flush():
        if buf:
            runs.append([cur_color, cur_font, "".join(buf)])
            buf.clear()

    last = 0
    for m in _TAG_RE.finditer(clean):
        buf.append(clean[last : m.start()])
        last = m.end()
        if m.group(0) == "{{":
            buf.append("{{")
            continue
        name = m.group(1).lower()
        arg = m.group(2).lower() if m.group(2) else None
        if _tag_code(m.group(1), m.group(2)) is None:
            buf.append(m.group(0))  # unknown tag: literal text
        elif (arg is None and name in COLORS) or (name == "color" and arg in COLORS):
            flush()
            cur_color = arg if name == "color" else name
        elif (arg is None and name in FONTS) or (name == "font" and arg in FONTS):
            flush()
            cur_font = arg if name == "font" else name
        else:
            return None  # non-style control code
    buf.append(clean[last:])
    flush()
    merged: list[tuple] = []
    for c, f, t in runs:
        if not t:
            continue
        if merged and merged[-1][0] == c and merged[-1][1] == f:
            merged[-1] = (c, f, merged[-1][2] + t)
        else:
            merged.append((c, f, t))
    return merged or [(color, font, "")]


def shortest_common_supersequence(a: list, b: list) -> list:
    """Shortest sequence containing both a and b as subsequences (small inputs)."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 or j == 0:
                dp[i][j] = i + j
            elif a[i - 1] == b[j - 1]:
                dp[i][j] = dp[i - 1][j - 1] + 1
            else:
                dp[i][j] = min(dp[i - 1][j], dp[i][j - 1]) + 1
    out, i, j = [], n, m
    while i or j:
        if i and j and a[i - 1] == b[j - 1]:
            out.append(a[i - 1]); i -= 1; j -= 1
        elif j == 0 or (i and dp[i - 1][j] < dp[i][j - 1]):  # ties: keep a's items first
            out.append(a[i - 1]); i -= 1
        else:
            out.append(b[j - 1]); j -= 1
    return out[::-1]


# --------------------------------------------------------------------------
# Packet construction
# --------------------------------------------------------------------------
def frame_parts(
    parts: list[str | bytes],
    *,
    type_code: str = TYPE_ALL_SIGNS,
    address: str = ADDRESS_BROADCAST,
    wakeup_nuls: int = MIN_WAKEUP_NULS,
) -> list[bytes]:
    """Like frame(), but split into chunks to be written with a pause between
    (the joined chunks equal frame(''.join(parts)))."""
    enc = [p.encode("ascii") if isinstance(p, str) else p for p in parts]
    whole = frame(b"".join(enc), type_code=type_code, address=address, wakeup_nuls=wakeup_nuls)
    out, pos = [], 0
    head = len(whole) - len(b"".join(enc)) - 1  # framing before the payload
    cuts = []
    acc = head
    for p in enc[:-1]:
        acc += len(p)
        cuts.append(acc)
    for c in cuts:
        out.append(whole[pos:c])
        pos = c
    out.append(whole[pos:])
    return out


def frame(
    payload: str | bytes,
    *,
    type_code: str = TYPE_ALL_SIGNS,
    address: str = ADDRESS_BROADCAST,
    wakeup_nuls: int = MIN_WAKEUP_NULS,
) -> bytes:
    """Wrap a command payload: NULs, SOH, type, address, STX, payload, EOT."""
    if isinstance(payload, str):
        payload = payload.encode("ascii")
    if len(type_code) != 1:
        raise ProtocolError("type code must be one character")
    if len(address) != 2:
        raise ProtocolError("address must be two characters")
    return (
        NUL * max(MIN_WAKEUP_NULS, wakeup_nuls)
        + SOH
        + type_code.encode("ascii")
        + address.encode("ascii")
        + STX
        + payload
        + EOT
    )


@dataclass(frozen=True)
class FileSpec:
    label: str
    kind: str  # "text" | "string" | "picture"
    size: int = 0  # bytes (text/string)
    height: int = 0  # pixels (picture)
    width: int = 0


# ---------------------------------------------------------------- pictures
# SMALL DOTS PICTURE files. Codes taken from the Alpha protocol spec as
# implemented by the alphasign / alphasignpy libraries; *unverified* on the
# 4200C. One ASCII character per pixel, each row ended by CR.
PIXEL_CODES = {"off": "0", "red": "1", "green": "2", "amber": "3"}
# the one-character palette used everywhere else in this project (and in the
# alpha-anim JSON format): '.' off, R red, G green, A amber
PIXEL_CHARS = {".": "0", "R": "1", "G": "2", "A": "3"}
PICTURE_COLOR_TRICOLOR = "2000"  # memory-config colour status ("1000" mono)
MAX_PICTURE_HEIGHT = 31  # 0x1F
MAX_PICTURE_WIDTH = 255  # 0xFF
# The sign needs >= 100 ms between the picture header (label, height, width)
# and the row data, so a picture packet is sent in two chunks.
PICTURE_HEADER_PAUSE = 0.1


def check_rows(rows: list[str]) -> tuple[int, int]:
    """Validate pixel rows ('.RGA' characters); return (height, width)."""
    if not rows:
        raise ProtocolError("picture has no rows")
    width = len(rows[0])
    if not 1 <= len(rows) <= MAX_PICTURE_HEIGHT:
        raise ProtocolError(f"picture height must be 1..{MAX_PICTURE_HEIGHT}")
    if not 1 <= width <= MAX_PICTURE_WIDTH:
        raise ProtocolError(f"picture width must be 1..{MAX_PICTURE_WIDTH}")
    for y, row in enumerate(rows):
        if len(row) != width:
            raise ProtocolError(f"row {y} is {len(row)} pixels wide, expected {width}")
        bad = set(row) - set(PIXEL_CHARS)
        if bad:
            raise ProtocolError(f"row {y} has invalid pixel characters {''.join(sorted(bad))!r}")
    return len(rows), width


def write_picture(label: str, rows: list[str]) -> tuple[str, str]:
    """WRITE SMALL DOTS PICTURE as (header, data).

    ``I`` + label + height (2 hex) + width (2 hex), then one row of pixel
    codes ('0' off, '1' red, '2' green, '3' amber) per line, each ended by CR.
    Send the header, wait PICTURE_HEADER_PAUSE, then the data.
    """
    check_label(label)
    h, w = check_rows(rows)
    table = str.maketrans(PIXEL_CHARS)
    data = "".join(row.translate(table) + NEWLINE for row in rows)
    return f"{CMD_WRITE_SMALL_DOTS}{label}{h:02X}{w:02X}", data


def call_picture(label: str) -> str:
    """Control code that shows a SMALL DOTS PICTURE inside TEXT."""
    return CALL_SMALL_DOTS + check_label(label)


def picture_bytes(height: int, width: int, *, wakeup_nuls: int = MIN_WAKEUP_NULS) -> int:
    """Bytes on the wire for one picture upload (framing included)."""
    return wakeup_nuls + 1 + 3 + 1 + 6 + height * (width + 1) + 1


def upload_seconds(nbytes: int, baudrate: int = 9600, *, pauses: int = 0) -> float:
    """8N1 = 10 bits per byte, plus the per-packet pauses."""
    return nbytes * 10 / baudrate + pauses


def memory_config(files: list[FileSpec]) -> str:
    """Build the ``E$`` memory-configuration payload. WIPES all sign files."""
    parts = [CMD_WRITE_SPECIAL + SPECIAL_MEMORY_CONFIG]
    for f in files:
        check_label(f.label)
        if f.kind == "text":
            if not 1 <= f.size <= 0xFFFF:
                raise ProtocolError("text file size out of range")
            parts.append(f"{f.label}AU{f.size:04X}FF00")
        elif f.kind == "string":
            if not 1 <= f.size <= MAX_STRING_SIZE:
                raise ProtocolError(f"string size must be 1..{MAX_STRING_SIZE}")
            parts.append(f"{f.label}BL{f.size:04X}0000")
        elif f.kind == "picture":
            if not (1 <= f.height <= MAX_PICTURE_HEIGHT and 1 <= f.width <= MAX_PICTURE_WIDTH):
                raise ProtocolError("picture size out of range")
            # label, 'D' (DOTS PICTURE), 'L' locked, height + width (2 hex each), colour status
            parts.append(f"{f.label}DL{f.height:02X}{f.width:02X}{PICTURE_COLOR_TRICOLOR}")
        else:
            raise ProtocolError(f"unsupported file kind {f.kind!r}")
    return "".join(parts)


def text_segment(
    body: str,
    *,
    mode: str = "hold",
    position: str = "middle",
    special: str | None = None,
) -> str:
    """One display segment: ESC + position + mode (+special) + already-encoded body."""
    return ESC + position_code(position) + mode_code(mode, special) + body


def write_text(label: str, segments: list[str]) -> str:
    """WRITE TEXT payload: ``A`` + label + segments."""
    return CMD_WRITE_TEXT + check_label(label) + "".join(segments)


def write_string(label: str, text: str) -> str:
    """WRITE STRING payload: ``G`` + label + plain ASCII text."""
    return CMD_WRITE_STRING + check_label(label) + text


def call_string(label: str) -> str:
    return CALL_STRING + check_label(label)


def describe(packet: bytes) -> str:
    """Human-readable rendering of a packet for logs (control bytes as <XX>)."""
    names = {0x00: "NUL", 0x01: "SOH", 0x02: "STX", 0x03: "ETX", 0x04: "EOT", 0x1B: "ESC"}
    out = []
    nul_run = 0
    for b in packet:
        if b == 0 and not out:
            nul_run += 1
            continue
        if nul_run:
            out.append(f"<NUL x{nul_run}>")
            nul_run = 0
        if 0x20 <= b <= 0x7E:
            out.append(chr(b))
        else:
            out.append(f"<{names.get(b, f'{b:02X}')}>")
    return "".join(out)


def catalog() -> dict:
    """Machine-readable code tables for the API / dashboard."""
    return {
        "colors": [{"name": k, "label": v.label, "code": v.code, "css": v.css} for k, v in COLORS.items()],
        "fonts": [
            {"name": k, "label": v.label, "code": v.code, "height": v.height, "wide": v.wide}
            for k, v in FONTS.items()
        ],
        "modes": [{"name": k, "label": v.label, "code": v.code} for k, v in MODES.items()],
        "specials": [{"name": k, "label": v.label, "code": v.code} for k, v in SPECIAL_MODES.items()],
        "positions": list(POSITIONS),
        "tags": (
            [f"{{{c}}}" for c in COLORS]
            + [f"{{{f}}}" for f in FONTS]
            + ["{speed:1}", "{speed:5}", "{nohold}", "{flash}", "{/flash}", "{wide}", "{/wide}", "{nl}", "{page}", "{time}"]
        ),
        "max_string_size": MAX_STRING_SIZE,
        "continuous_modes": sorted(CONTINUOUS_MODES),
        "continuous_specials": sorted(CONTINUOUS_SPECIALS),
    }
