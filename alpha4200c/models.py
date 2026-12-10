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


class Page(_Styled):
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


class DisplayRequest(_Styled):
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

    @field_validator("color2")
    @classmethod
    def _v_color2(cls, v):
        return _check(v, protocol.COLORS, "color")

    @model_validator(mode="after")
    def _v_content(self):
        if self.pages and self.live:
            raise ValueError("'pages' cannot be combined with 'live'")
        if not self.pages and self.text is None and self.text2 is None:
            raise ValueError("provide 'text' or 'pages'")
        return self


class AlertRequest(_Styled):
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
