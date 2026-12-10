"""Dynamic tokens: values computed on the Pi and refreshed while displayed.

Unlike sign control tags (``{red}``, ``{time}``...) these are replaced with
text by the service before anything is sent. ``DisplayManager`` re-resolves
them every ``sign.dynamic_refresh_seconds`` and only writes to the sign when
the resulting text changed.

Tokens
  {date}                 Pi's date, default format "Thu Dec 5" (%a %b %-d)
  {date:%A %B %d}        any strftime format (also works for clock: {date:%H:%M})
  {days_until:12-25}     days until the next Dec 25 (yearly); 0 on the day
  {days_until:2027-06-01}  days until a fixed date (never below 0)
  {days_label:12-25}     "day" or "days" to match the number above
  {days_since:2020-01-01}  days elapsed since a date
  {temp} {high} {low} {unit}   current / today's high / low temperature, F or C
  {conditions}           today's forecast text, e.g. "Partly cloudy"
  {rain}                 today's max precipitation probability (number)
  {forecast}             "Partly cloudy Hi 72 Lo 55" (+ " Rain 40%" when >= 20%)
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Callable

TOKEN_NAMES = (
    "date", "days_until", "days_label", "days_since",
    "temp", "high", "low", "unit", "conditions", "rain", "forecast",
)
WEATHER_TOKENS = {"temp", "high", "low", "unit", "conditions", "rain", "forecast"}

# "{{" is kept as-is so protocol.translate_tags can turn it into a literal "{".
DYN_RE = re.compile(r"\{\{|\{(" + "|".join(TOKEN_NAMES) + r")(?::([^{}]*))?\}", re.IGNORECASE)
DEFAULT_DATE_FORMAT = "%a %b %-d"


def _strftime(when: dt.datetime, fmt: str) -> str:
    """strftime with %-d / %-m / %-I (no zero padding) on every platform."""
    try:
        out = when.strftime(fmt)
        if "%-" not in out:  # glibc (Raspberry Pi OS) handles %-d natively
            return out
    except ValueError:
        pass
    for code, val in (("%-d", when.day), ("%-m", when.month), ("%-H", when.hour),
                      ("%-I", when.hour % 12 or 12), ("%-M", when.minute)):
        fmt = fmt.replace(code, str(val))
    return when.strftime(fmt)


def has_tokens(text: str | None) -> bool:
    return bool(text) and any(m.group(0) != "{{" for m in DYN_RE.finditer(text))


def _parse_target(arg: str, today: dt.date) -> tuple[dt.date, bool]:
    """'MM-DD' -> next yearly occurrence; 'YYYY-MM-DD' -> fixed date."""
    arg = (arg or "").strip()
    parts = arg.split("-")
    if len(parts) == 3:
        return dt.date(int(parts[0]), int(parts[1]), int(parts[2])), False
    if len(parts) == 2:
        month, day = int(parts[0]), int(parts[1])
        for year in range(today.year, today.year + 9):  # Feb 29 needs a leap year
            try:
                d = dt.date(year, month, day)
            except ValueError:
                continue
            if d >= today:
                return d, True
    raise ValueError(f"bad date {arg!r}: use MM-DD or YYYY-MM-DD")


def days_until(arg: str, today: dt.date) -> int:
    target, _ = _parse_target(arg, today)
    return max(0, (target - today).days)


class Resolver:
    def __init__(self, weather=None, now: Callable[[], dt.datetime] = dt.datetime.now):
        self.weather = weather
        self.now = now

    def resolve(self, text: str | None) -> str:
        if not text:
            return text or ""
        now = self.now()
        today = now.date()

        def repl(m: re.Match[str]) -> str:
            if m.group(0) == "{{":
                return "{{"
            name, arg = m.group(1).lower(), m.group(2)
            try:
                if name == "date":
                    return _strftime(now, arg or DEFAULT_DATE_FORMAT)
                if name == "days_until":
                    return str(days_until(arg, today))
                if name == "days_label":
                    return "day" if days_until(arg, today) == 1 else "days"
                if name == "days_since":
                    target, _ = _parse_target(arg, today)
                    return str(max(0, (today - target).days))
                if name in WEATHER_TOKENS:
                    return self.weather.value(name) if self.weather else "--"
            except (ValueError, TypeError):
                return "??"
            return m.group(0)

        return DYN_RE.sub(repl, text)
