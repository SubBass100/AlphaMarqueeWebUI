"""Pydantic models for requests and display state."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, field_validator, model_validator

from . import protocol

Position = Literal["middle", "top", "bottom", "fill", "left", "right"]
Layout = Literal["single", "double"]


def _check(value: str | None, table: dict, what: str) -> str | None:
    if value in (None, ""):
        return None
    if value not in table:
        raise ValueError(f"unknown {what} {value!r}; valid: {', '.join(table)}")
    return value


class _Styled(BaseModel):
    color: str | None = None
    font: str | None = None
    mode: str | None = None
    special: str | None = None

    @field_validator("color")
    @classmethod
    def _v_color(cls, v):
        return _check(v, protocol.COLORS, "color")

    @field_validator("font")
    @classmethod
    def _v_font(cls, v):
        return _check(v, protocol.FONTS, "font")

    @field_validator("mode")
    @classmethod
    def _v_mode(cls, v):
        return _check(v, protocol.MODES, "mode")

    @field_validator("special")
    @classmethod
    def _v_special(cls, v):
        return _check(v, protocol.SPECIAL_MODES, "special effect")

    @model_validator(mode="after")
    def _v_special_needed(self):
        if self.mode == "special" and not self.special:
            raise ValueError("mode 'special' requires 'special' (e.g. 'twinkle')")
        return self


IconPos = Literal["left", "right", "both"]
IconSize = Literal[16, 8, 7]
GraphicRef = Annotated[str | None, Field(max_length=64)]


def _ref(v):
    """Graphic references may be given as an id (int) or a name."""
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)
    return v


class _Iconed(BaseModel):
    """Optional picture shown beside the text.

    ``icon``: a saved icon's id or name, or a built-in icon name (sun, cloud,
    rain, snow, tree, heart, arrow_left, arrow_right, coffee, bell, star,
    warning). ``icon_size`` picks the built-in's size (16, 8 or 7; default 16
    on a 1-line layout, 8 on a 2-line one); saved icons keep their own size.
    """

    icon: GraphicRef = None
    icon_size: IconSize | None = None
    icon_pos: IconPos = "left"

    @field_validator("icon", mode="before")
    @classmethod
    def _v_icon(cls, v):
        return _ref(v)


class Page(_Styled, _Iconed):
    """One segment of a TEXT file (one 'page' of a rotation, or one line)."""

    text: str = Field("", max_length=2000)
    mode: str | None = "hold"
    position: Position = "middle"
    duration: float | None = Field(
        None, ge=1, le=3600,
        description="seconds to show this page in a rotation; if any page sets it, the Pi times the rotation",
    )
    repeat: bool = Field(
        False,
        description="timed rotations: replay the transition for the whole duration (the sign's own loop) "
        "instead of playing it once and holding the message until the next page",
    )
    anim: GraphicRef = Field(
        None, description="show a saved animation (id or name) instead of text; see /api/animations"
    )

    @field_validator("anim", mode="before")
    @classmethod
    def _v_anim(cls, v):
        return _ref(v)


class DisplayRequest(_Styled, _Iconed):
    """Body of POST /api/display and of presets.

    - ``live: true`` -> zero-flicker STRING update. Omitted style fields inherit
      from the current live frame.
    - ``pages`` -> multi-message rotation in one TEXT file.
    - otherwise ``text`` (+ ``text2`` for the bottom line of a double layout).
    """

    text: str | None = Field(None, max_length=2000)
    text2: str | None = Field(None, max_length=2000)
    color2: str | None = None
    layout: Layout | None = None
    live: bool = False
    pages: list[Page] | None = Field(None, max_length=32)
    icon2: GraphicRef = Field(None, description="icon for the bottom line of a 2-line layout")
    anim: GraphicRef = Field(None, description="show a saved animation (id or name)")

    @field_validator("icon2", "anim", mode="before")
    @classmethod
    def _v_refs(cls, v):
        return _ref(v)

    @field_validator("color2")
    @classmethod
    def _v_color2(cls, v):
        return _check(v, protocol.COLORS, "color")

    @model_validator(mode="after")
    def _v_content(self):
        if self.pages and self.live:
            raise ValueError("'pages' cannot be combined with 'live'")
        if self.anim and (self.pages or self.live):
            raise ValueError("'anim' cannot be combined with 'pages' or 'live' (add it as a page instead)")
        if not self.pages and self.text is None and self.text2 is None and not self.anim:
            raise ValueError("provide 'text', 'pages' or 'anim'")
        return self


class AlertRequest(_Styled, _Iconed):
    text: str = Field(..., max_length=2000)
    text2: str | None = Field(None, max_length=2000)
    color2: str | None = None
    layout: Layout | None = None
    seconds: int | None = Field(None, ge=1, le=3600)
    color: str | None = "red"
    mode: str | None = "flash"

    @field_validator("color2")
    @classmethod
    def _v_color2(cls, v):
        return _check(v, protocol.COLORS, "color")

    def to_display(self) -> DisplayRequest:
        return DisplayRequest(
            text=self.text,
            text2=self.text2,
            layout=self.layout,
            color=self.color,
            color2=self.color2,
            font=self.font,
            mode=self.mode,
            special=self.special,
            icon=self.icon,
            icon_size=self.icon_size,
            icon_pos=self.icon_pos,
        )


# ----------------------------------------------------------------- states
class TextState(BaseModel):
    kind: Literal["text"] = "text"
    pages: list[Page]


class LiveState(BaseModel):
    kind: Literal["live"] = "live"
    layout: Layout = "single"
    lines: list[str] = Field(default_factory=lambda: [""])
    color: str | None = None
    color2: str | None = None
    font: str | None = None
    mode: str = "hold"
    special: str | None = None
    icon: str | None = None
    icon2: str | None = None
    icon_size: IconSize | None = None
    icon_pos: IconPos = "left"


class ClearState(BaseModel):
    kind: Literal["clear"] = "clear"


DisplayState = Annotated[Union[TextState, LiveState, ClearState], Field(discriminator="kind")]


class StateEnvelope(BaseModel):
    state: DisplayState


# ----------------------------------------------------------------- presets
class PresetIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    description: str = Field("", max_length=256)
    request: DisplayRequest


class Preset(PresetIn):
    id: int
    created_at: float
    updated_at: float


# ----------------------------------------------------------------- saved playlists + schedule
class PlaylistIn(BaseModel):
    """A named rotation playlist (the dashboard's playlist pages)."""

    name: str = Field(..., min_length=1, max_length=64)
    pages: list[Page] = Field(..., min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _graphic_name(v)


_HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class ScheduleIn(BaseModel):
    """Weekly rule (the Pi's local clock):
    - action "playlist": on these days at `time`, show a saved playlist;
    - action "off": blank the sign from `time` until `until` (an `until` at or
      before `time` ends the next day, e.g. 23:00-06:30). `days` are the days
      the off period starts."""

    action: Literal["playlist", "off"] = "playlist"
    playlist: str | int | None = Field(None, description="saved playlist id or name (action playlist)")
    days: list[int] = Field(..., min_length=1, max_length=7, description="0 = Monday ... 6 = Sunday")
    time: str = Field(..., pattern=_HHMM, description="HH:MM, 24-hour")
    until: str | None = Field(None, pattern=_HHMM, description="HH:MM end of an off period")
    enabled: bool = True
    name: str = Field("", max_length=64)

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("days are 0 (Monday) to 6 (Sunday)")
        return sorted(set(v))

    @model_validator(mode="after")
    def _action(self):
        if self.action == "playlist":
            if self.playlist in (None, ""):
                raise ValueError("a playlist rule needs \"playlist\" (id or name)")
            self.until = None
        else:
            if not self.until:
                raise ValueError("an off period needs \"until\" (HH:MM)")
            if self.until == self.time:
                raise ValueError("\"until\" must differ from \"time\"")
            self.playlist = None
        return self


# ----------------------------------------------------------------- graphics
def _graphic_name(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("name must not be empty")
    if v.isdigit():
        raise ValueError("name must not be only digits (digits are used for ids)")
    return v


class IconIn(BaseModel):
    """A saved icon: up to 16x16 pixels, one '.RGA' character per pixel."""

    name: str = Field(..., min_length=1, max_length=64)
    rows: list[str] = Field(..., min_length=1, max_length=16)

    @field_validator("name")
    @classmethod
    def _v_name(cls, v):
        return _graphic_name(v)

    @field_validator("rows")
    @classmethod
    def _v_rows(cls, v):
        h, w = protocol.check_rows(v)
        if w > 16:
            raise ValueError(f"icons are at most 16 pixels wide (got {w})")
        return v

