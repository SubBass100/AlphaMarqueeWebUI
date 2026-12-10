"""Pictures for the sign: built-in icons, the icon library, and the cache of
picture files on the sign.

Pixels everywhere in the project use the one-character palette
``.`` off, ``R`` red, ``G`` green, ``A`` amber (see protocol.PIXEL_CHARS).
A picture is a list of equal-length rows of those characters.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

from . import graphics_format, protocol

ICON_SIZES = (16, 8, 7)
MAX_ICON = 16


@dataclass(frozen=True)
class Picture:
    rows: tuple[str, ...]
    ns: str = ""  # key namespace: "" icons, "anim:" animation frames (separate pools)

    @property
    def height(self) -> int:
        return len(self.rows)

    @property
    def width(self) -> int:
        return len(self.rows[0]) if self.rows else 0

    @property
    def key(self) -> str:
        """Content identity: same pixels -> same key (used by the upload cache)."""
        h = hashlib.sha1(f"{self.height}x{self.width}:{''.join(self.rows)}".encode()).hexdigest()
        return self.ns + h[:16]

    @classmethod
    def of(cls, rows, ns: str = "") -> Picture:
        rows = tuple(rows)
        protocol.check_rows(list(rows))
        return cls(rows, ns)


# --------------------------------------------------------------- built-ins
# Hand-drawn 16x16 and 8x8 art. 7x7 is derived from 8x8 (see _shrink7).
_B16: dict[str, list[str]] = {
    "sun": [
        "................",
        ".......A........",
        "..A....A....A...",
        "...A.......A....",
        "......AAA.......",
        ".....AAAAA......",
        "....AAAAAAA.....",
        ".AA.AAAAAAA.AA..",
        "....AAAAAAA.....",
        ".....AAAAA......",
        "......AAA.......",
        "...A.......A....",
        "..A....A....A...",
        ".......A........",
        "................",
        "................",
    ],
    "cloud": [
        "................",
        "................",
        "................",
        "................",
        "......AAA.......",
        ".....A...A......",
        "...AAA....AA....",
        "..A.........A...",
        ".A...........A..",
        ".A...........A..",
        "..AAAAAAAAAAA...",
        "................",
        "................",
        "................",
        "................",
        "................",
    ],
    "rain": [
        "................",
        "......AAA.......",
        ".....A...A......",
        "...AAA....AA....",
        "..A.........A...",
        ".A...........A..",
        ".A...........A..",
        "..AAAAAAAAAAA...",
        "................",
        "...G...G...G....",
        "..G...G...G.....",
        "................",
        ".....G...G...G..",
        "....G...G...G...",
        "................",
        "................",
    ],
    "snow": [
        "................",
        ".......A........",
        ".....A.A.A......",
        "......AAA.......",
        "..A....A....A...",
        "...A...A...A....",
        "..A.A..A..A.A...",
        ".AAAAAAAAAAAAA..",
        "..A.A..A..A.A...",
        "...A...A...A....",
        "..A....A....A...",
        "......AAA.......",
        ".....A.A.A......",
        ".......A........",
        "................",
        "................",
    ],
    "tree": [
        ".......A........",
        "......AAA.......",
        ".......A........",
        "......GGG.......",
        ".....GGRGG......",
        "....GGGGGGG.....",
        "......GGG.......",
        ".....GGGGAG.....",
        "....GRGGGGGG....",
        "...GGGGGGRGGG...",
        ".....GGGGG......",
        "....GGAGGGGG....",
        "...GGGGGGGRGG...",
        "..GGGRGGGGGGGG..",
        "......RRR.......",
        "......RRR.......",
    ],
    "heart": [
        "................",
        "................",
        "..RRR.....RRR...",
        ".RRRRR...RRRRR..",
        "RRRRRRR.RRRRRRR.",
        "RRRRRRRRRRRRRRR.",
        "RRRRRRRRRRRRRRR.",
        "RRRRRRRRRRRRRRR.",
        ".RRRRRRRRRRRRR..",
        "..RRRRRRRRRRR...",
        "...RRRRRRRRR....",
        "....RRRRRRR.....",
        ".....RRRRR......",
        "......RRR.......",
        ".......R........",
        "................",
    ],
    "arrow_left": [
        "................",
        "................",
        "................",
        "......G.........",
        ".....GG.........",
        "....GGG.........",
        "...GGGGGGGGGGG..",
        "..GGGGGGGGGGGG..",
        "..GGGGGGGGGGGG..",
        "...GGGGGGGGGGG..",
        "....GGG.........",
        ".....GG.........",
        "......G.........",
        "................",
        "................",
        "................",
    ],
    "arrow_right": [],  # mirrored from arrow_left below
    "coffee": [
        "................",
        "....A...A.......",
        ".....A...A......",
        "....A...A.......",
        ".....A...A......",
        "................",
        ".RRRRRRRRRRR....",
        ".RAAAAAAAAAR....",
        ".RAAAAAAAAARRR..",
        ".RAAAAAAAAAR.R..",
        ".RAAAAAAAAAR.R..",
        ".RAAAAAAAAARRR..",
        "..RAAAAAAAR.....",
        "...RRRRRRR......",
        "RRRRRRRRRRRRRR..",
        "................",
    ],
    "bell": [
        ".......A........",
        "......AAA.......",
        ".....AAAAA......",
        "....AAAAAAA.....",
        "....AAAAAAA.....",
        "....AAAAAAA.....",
        "....AAAAAAA.....",
        "....AAAAAAA.....",
        "...AAAAAAAAA....",
        "...AAAAAAAAA....",
        "..AAAAAAAAAAA...",
        ".AAAAAAAAAAAAA..",
        ".AAAAAAAAAAAAA..",
        "................",
        "......RRR.......",
        ".......R........",
    ],
    "star": [
        ".......A........",
        ".......A........",
        "......AAA.......",
        "......AAA.......",
        ".....AAAAA......",
        "AAAAAAAAAAAAAAA.",
        ".AAAAAAAAAAAAA..",
        "..AAAAAAAAAAA...",
        "...AAAAAAAAA....",
        "....AAAAAAA.....",
        "....AAAAAAA.....",
        "...AAAA.AAAA....",
        "...AAA...AAA....",
        "..AAA.....AAA...",
        "..A.........A...",
        "................",
    ],
    "warning": [
        ".......A........",
        "......AAA.......",
        "......A.A.......",
        ".....AA.AA......",
        ".....A.R.A......",
        "....AA.R.AA.....",
        "....A..R..A.....",
        "...AA..R..AA....",
        "...A...R...A....",
        "..AA...R...AA...",
        "..A.........A...",
        ".AA....R....AA..",
        ".A...........A..",
        "AAAAAAAAAAAAAAA.",
        "................",
        "................",
    ],
}

_B8: dict[str, list[str]] = {
    "sun": [
        "A..A..A.",
        ".A.A.A..",
        "..AAA...",
        "AAAAAAA.",
        "..AAA...",
        ".A.A.A..",
        "A..A..A.",
        "........",
    ],
    "cloud": [
        "........",
        "..AA....",
        ".A..AA..",
        "A.....A.",
        "A.....A.",
        ".AAAAA..",
        "........",
        "........",
    ],
    "rain": [
        "..AA....",
        ".A..AA..",
        "A.....A.",
        ".AAAAA..",
        "........",
        ".G.G.G..",
        "G.G.G...",
        "........",
    ],
    "snow": [
        "...A....",
        ".A.A.A..",
        "..AAA...",
        "AAAAAAA.",
        "..AAA...",
        ".A.A.A..",
        "...A....",
        "........",
    ],
    "tree": [
        "...A....",
        "...G....",
        "..GRG...",
        ".GGGGG..",
        "..GAG...",
        ".GGGRG..",
        "GGRGGGG.",
        "...R....",
    ],
    "heart": [
        ".RR.RR..",
        "RRRRRRR.",
        "RRRRRRR.",
        "RRRRRRR.",
        ".RRRRR..",
        "..RRR...",
        "...R....",
        "........",
    ],
    "arrow_left": [
        "........",
        "..G.....",
        ".GG.....",
        "GGGGGGG.",
        ".GG.....",
        "..G.....",
        "........",
        "........",
    ],
    "arrow_right": [],
    "coffee": [
        ".A.A....",
        "A.A.....",
        "RRRRRR..",
        "RAAAARRR",
        "RAAAAR.R",
        "RAAAARRR",
        ".RAAR...",
        "RRRRRRR.",
    ],
    "bell": [
        "...A....",
        "..AAA...",
        "..AAA...",
        "..AAA...",
        ".AAAAA..",
        "AAAAAAA.",
        "........",
        "...R....",
    ],
    "star": [
        "...A....",
        "...A....",
        "AAAAAAA.",
        ".AAAAA..",
        "..AAA...",
        ".AA.AA..",
        ".A...A..",
        "........",
    ],
    "warning": [
        "...A....",
        "..A.A...",
        "..ARA...",
        ".A.R.A..",
        ".A.R.A..",
        "A.....A.",
        "A..R..A.",
        "AAAAAAA.",
    ],
}

BUILTIN_LABELS = {
    "sun": "Sun", "cloud": "Cloud", "rain": "Rain", "snow": "Snow", "tree": "Christmas tree",
    "heart": "Heart", "arrow_left": "Arrow left", "arrow_right": "Arrow right", "coffee": "Coffee cup",
    "bell": "Bell", "star": "Star", "warning": "Warning",
}


def _mirror(rows: list[str]) -> list[str]:
    """Flip left-right, keeping the blank right-hand column on the right."""
    w = len(rows[0])
    body = [r[: w - 1][::-1] + r[w - 1 :] for r in rows]
    return body


def _shrink7(rows: list[str]) -> list[str]:
    """8x8 -> 7x7 by dropping the emptiest row and column (edges win ties)."""
    def lit(line: str) -> int:
        return sum(c != "." for c in line)

    def pick(lines: list[str]) -> int:
        order = [len(lines) - 1, 0] + list(range(1, len(lines) - 1))
        return min(order, key=lambda i: (lit(lines[i]), order.index(i)))

    r = pick(rows)
    rows = [row for i, row in enumerate(rows) if i != r]
    cols = ["".join(row[x] for row in rows) for x in range(len(rows[0]))]
    c = pick(cols)
    return ["".join(ch for x, ch in enumerate(row) if x != c) for row in rows]


# hand-drawn where dropping a row/column loses something important
_B7: dict[str, list[str]] = {
    "warning": ["...A...", "..ARA..", "..ARA..", ".A.R.A.", ".A...A.", "A..R..A", "AAAAAAA"],
    "tree": ["...A...", "..GRG..", ".GGGGG.", "..GAG..", ".GGGRG.", "GGRGGGG", "...R..."],
}

_B16["arrow_right"] = _mirror(_B16["arrow_left"])
_B8["arrow_right"] = _mirror(_B8["arrow_left"])

BUILTIN_ICONS: dict[str, dict[int, Picture]] = {
    name: {16: Picture.of(_B16[name]), 8: Picture.of(_B8[name]), 7: Picture.of(_B7.get(name) or _shrink7(_B8[name]))}
    for name in BUILTIN_LABELS
}


def builtin_catalog() -> list[dict]:
    return [
        {"name": n, "label": BUILTIN_LABELS[n], "sizes": {str(s): list(p.rows) for s, p in BUILTIN_ICONS[n].items()}}
        for n in BUILTIN_LABELS
    ]


# --------------------------------------------------------------- library
class UnknownGraphic(LookupError):
    pass


class GraphicsLibrary:
    """Resolve icon/animation references (id, name or built-in name)."""

    def __init__(self, store=None):
        self.store = store

    def find(self, kind: str, ref) -> dict | None:
        if self.store is None or ref in (None, ""):
            return None
        return self.store.find_graphic(kind, ref)

    def icon(self, ref, size: int | None = None) -> Picture:
        """User icons first (by id or name), then built-ins. Raises UnknownGraphic."""
        g = self.find("icon", ref)
        if g is not None:
            return Picture.of(g["data"]["rows"])
        name = str(ref).lower().removeprefix("builtin:")
        if name in BUILTIN_ICONS:
            return BUILTIN_ICONS[name][size if size in ICON_SIZES else 16]
        raise UnknownGraphic(f"unknown icon {ref!r}")

    def icon_or_none(self, ref, size: int | None = None) -> Picture | None:
        try:
            return self.icon(ref, size)
        except (UnknownGraphic, protocol.ProtocolError):
            return None

    def animation(self, ref) -> dict:
        """A saved animation's normalized alpha-anim document. Raises UnknownGraphic."""
        g = self.find("animation", ref)
        if g is None:
            raise UnknownGraphic(f"unknown animation {ref!r}")
        return {**g["data"], "name": g["name"], "id": g["id"]}

    def icon_catalog(self) -> dict:
        saved = self.store.list_graphics("icon") if self.store is not None else []
        return {"builtin": builtin_catalog(), "saved": saved}


# --------------------------------------------------------------- animations
ANIM_NS = "anim:"


@dataclass(frozen=True)
class AnimProgram:
    """An animation ready for the sign: one picture per frame (sized for the
    anim picture files) plus timing and the optional "area" text layer."""

    pictures: tuple[Picture, ...]
    delays: tuple[float, ...]  # seconds per frame
    area: dict | None
    repeat: int  # 0 = loop forever
    hold_last: float  # seconds the last frame stays after the repeats

    @property
    def distinct(self) -> dict[str, Picture]:
        return {p.key: p for p in self.pictures}


def anim_program(doc: dict, slot_w: int, slot_h: int, hold_last_default: float = 10.0) -> AnimProgram:
    """Place a normalized document's frames into picture-file sized frames.

    With no "area" text and full-sign picture files (200x16) each frame is
    padded to the whole sign, so x/y are exact. Otherwise each frame is the
    picture's own width, padded vertically to the line height at its y, and
    the sign centres it (with the area text beside it).
    """
    w, h = doc["width"], doc["height"]
    x, y = doc.get("x", 0), doc.get("y", 0)
    area = graphics_format.area_text(doc)
    sw, sh = graphics_format.SIGN_WIDTH, graphics_format.SIGN_HEIGHT
    if area is None and slot_w >= sw and slot_h >= sh:
        W, H, ox, oy = sw, sh, x, y
    else:
        H = min(slot_h, sh)
        if w > slot_w or h > H:
            raise protocol.ProtocolError(
                f"animation is {w}x{h} but the animation picture files are {slot_w}x{slot_h} "
                "(sign.anim_frame_width / anim_frame_height)"
            )
        W, ox, oy = w, 0, min(y, H - h)
    pics = []
    for rows in graphics_format.bake(doc):
        grid = [["."] * W for _ in range(H)]
        for r, row in enumerate(rows):
            for c, ch in enumerate(row):
                if 0 <= oy + r < H and 0 <= ox + c < W:
                    grid[oy + r][ox + c] = ch
        pics.append(Picture.of(["".join(g) for g in grid], ANIM_NS))
    hold_last = doc.get("hold_last_ms")
    return AnimProgram(
        pictures=tuple(pics),
        delays=tuple(f["delay_ms"] / 1000 for f in doc["frames"]),
        area=area,
        repeat=doc.get("repeat", 0),
        hold_last=hold_last / 1000 if hold_last else hold_last_default,
    )


# --------------------------------------------------------------- slot cache
class PoolFull(protocol.ProtocolError):
    pass


@dataclass
class PictureSlots:
    """Which picture is in which picture file on the sign.

    ``plan`` assigns labels without touching the sign: a picture already on
    the sign keeps its label (no upload); a new one goes to an empty or
    least-recently-used file, avoiding files that are visible right now when
    it can. ``commit`` records the uploads once they are queued.
    """

    labels: tuple[str, ...]
    on_sign: dict[str, str] = field(default_factory=dict)  # label -> picture key
    used_at: dict[str, float] = field(default_factory=dict)

    def reset(self) -> None:
        self.on_sign.clear()
        self.used_at.clear()

    def plan(
        self, pictures: dict[str, Picture], avoid: set[str] | frozenset = frozenset()
    ) -> tuple[dict[str, str], list[tuple[str, Picture]]]:
        if len(pictures) > len(self.labels):
            raise PoolFull(
                f"needs {len(pictures)} different pictures at once, but only {len(self.labels)} picture files "
                "are allocated (sign.icon_pool_size / sign.anim_pool_size)"
            )
        holder = {key: lbl for lbl, key in self.on_sign.items() if lbl in self.labels}
        assign: dict[str, str] = {}
        for key in pictures:
            if key in holder:
                assign[key] = holder[key]
        taken = set(assign.values())
        uploads: list[tuple[str, Picture]] = []
        for key, pic in pictures.items():
            if key in assign:
                continue
            free = [lbl for lbl in self.labels if lbl not in taken]
            pref = [lbl for lbl in free if lbl not in avoid] or free
            lbl = min(pref, key=lambda x: (x in self.on_sign, self.used_at.get(x, 0.0), self.labels.index(x)))
            assign[key] = lbl
            taken.add(lbl)
            uploads.append((lbl, pic))
        return assign, uploads

    def commit(self, assign: dict[str, str], uploads: list[tuple[str, Picture]]) -> None:
        now = time.monotonic()
        for lbl, pic in uploads:
            self.on_sign[lbl] = pic.key
        for lbl in assign.values():
            self.used_at[lbl] = now
