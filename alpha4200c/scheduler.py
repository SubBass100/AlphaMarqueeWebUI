"""Weekly schedule: show saved playlists at set times and blank the sign
during "off" periods. Uses the Pi's local clock and timezone.

Rules live in the SQLite ``schedules`` table (``Store.*_schedule``):
  {action: "playlist", playlist: <id>, days: [0..6], time: "HH:MM", enabled, name}
  {action: "off", days, time: "HH:MM", until: "HH:MM", enabled, name}
plus bookkeeping written by the scheduler: last_run (timestamp of the start
it last handled) and last_error.

Every tick (and once at startup):
- Off periods are worked out from the clock alone: if now is inside any
  enabled window, the sign is blank (``DisplayManager.set_blank``); else
  not. So a reboot in the middle of the night comes back blank. "Wake"
  (``wake()``) ends the off periods running at that moment early; it is
  remembered in kv ``schedule_wake`` ({at, until}) so a reboot doesn't
  blank again. Rules added or edited after the wake are not affected.
- Playlist rules fire once per start time. A start missed while the Pi was
  off is caught up at boot if it is less than ``CATCHUP`` old (only the
  latest one). A rule never fires for a start before it was created or last
  edited.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Callable

from pydantic import ValidationError

from . import protocol
from .models import DisplayRequest

log = logging.getLogger(__name__)

CATCHUP = timedelta(hours=24)
WAKE_KEY = "schedule_wake"
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _at(d: date, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(d.year, d.month, d.day, int(h), int(m))


def last_start(rule: dict, now: datetime) -> datetime | None:
    """The latest start at or before now (looking back a week)."""
    for k in range(8):
        d = now.date() - timedelta(days=k)
        if d.weekday() in rule["days"]:
            t = _at(d, rule["time"])
            if t <= now:
                return t
    return None


def next_start(rule: dict, now: datetime) -> datetime | None:
    for k in range(8):
        d = now.date() + timedelta(days=k)
        if d.weekday() in rule["days"]:
            t = _at(d, rule["time"])
            if t > now:
                return t
    return None


def window_end(rule: dict, start: datetime) -> datetime:
    """End of the off period that starts at `start` (next day if until <= time)."""
    end = _at(start.date(), rule["until"])
    return end if end > start else end + timedelta(days=1)


def active_off(rule: dict, now: datetime) -> tuple[datetime, datetime] | None:
    s = last_start(rule, now)
    if s is None:
        return None
    e = window_end(rule, s)
    return (s, e) if now < e else None


def days_label(days: list[int]) -> str:
    ds = sorted(days)
    if ds == list(range(7)):
        return "Every day"
    if ds == [0, 1, 2, 3, 4]:
        return "Weekdays"
    if ds == [5, 6]:
        return "Weekends"
    return ", ".join(DAY_NAMES[d] for d in ds)


class Scheduler:
    def __init__(self, store, manager, *, now: Callable[[], datetime] = datetime.now, interval: float = 15.0):
        self.store = store
        self.manager = manager
        self._now = now
        self.interval = interval
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def run():
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("schedule tick failed")
                if self._stop.wait(self.interval):
                    return

        self._thread = threading.Thread(target=run, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------ the work
    def _rules(self) -> list[dict]:
        return [r for r in self.store.list_schedules() if r.get("enabled", True)]

    def current_off(self, now: datetime | None = None) -> tuple[dict, datetime, datetime] | None:
        """(rule, start, end) of the off period the sign should be in now, if any."""
        now = now or self._now()
        best = None
        for r in self._rules():
            if r.get("action") != "off":
                continue
            w = active_off(r, now)
            if w and not self._woken(r, w) and (best is None or w[1] > best[2]):
                best = (r, *w)
        return best

    def _woken(self, rule: dict, window: tuple[datetime, datetime]) -> bool:
        """Was this off period ended early with "Turn on now"? Only periods that
        had started, of rules not changed since, before the wake count."""
        wake = self.store.get(WAKE_KEY)
        if not isinstance(wake, dict):
            return False
        at = wake.get("at", 0)
        return (window[1].timestamp() <= wake.get("until", 0) and window[0].timestamp() <= at
                and (rule.get("updated_at") or 0) <= at)

    def tick(self) -> None:
        with self._lock:
            now = self._now()
            off = self.current_off(now)
            if off:
                rule, _, end = off
                self.manager.set_blank(f"off: {rule.get('name') or days_label(rule['days'])} "
                                       f"{rule['time']}-{rule['until']}", until=end.timestamp())
            elif self.manager.blanked and str(self.manager.blanked.get("reason", "")).startswith("off:"):
                self.manager.set_blank(None)
            self._fire_playlists(now)

    def _fire_playlists(self, now: datetime) -> None:
        due: list[tuple[datetime, dict]] = []
        for r in self._rules():
            if r.get("action", "playlist") != "playlist":
                continue
            s = last_start(r, now)
            if s is None or now - s > CATCHUP:
                continue
            if s.timestamp() <= max(r.get("last_run") or 0, r.get("updated_at") or 0):
                continue
            due.append((s, r))
        if not due:
            return
        due.sort(key=lambda x: x[0])
        for s, r in due[:-1]:  # superseded by a later start: don't play old ones
            self._save(r, last_run=s.timestamp())
        s, r = due[-1]
        self.run_rule(r, last_run=s.timestamp())

    def run_rule(self, rule: dict, last_run: float | None = None) -> str | None:
        """Show the rule's playlist now. Returns an error message or None."""
        error = None
        pl = self.store.find_graphic("playlist", rule.get("playlist"))
        if not pl:
            error = "the playlist was deleted"
        else:
            try:
                req = DisplayRequest(pages=pl["data"]["pages"])
                self.manager.show(req, source=f"schedule:{pl['name']}")
                log.info("schedule: showing playlist %r", pl["name"])
            except (protocol.ProtocolError, ValidationError, KeyError) as exc:
                error = str(exc)
        if error:
            log.warning("schedule rule %s: %s", rule.get("id"), error)
        self._save(rule, last_run=last_run if last_run is not None else rule.get("last_run"), last_error=error)
        return error

    def _save(self, rule: dict, **changes) -> None:
        data = {k: v for k, v in rule.items() if k not in ("id", "created_at", "updated_at")}
        data.update(changes)
        self.store.update_schedule(rule["id"], data, touch=False)

    def wake(self) -> bool:
        """End the current off period early (until the next one starts)."""
        with self._lock:
            off = self.current_off()
            if not off:
                return False
            now = self._now()
            until = max(w[1].timestamp() for r in self._rules() if r.get("action") == "off"
                        for w in [active_off(r, now)] if w)
            self.store.set(WAKE_KEY, {"at": now.timestamp(), "until": until})
            self.manager.set_blank(None)
            return True

    # ------------------------------------------------------------ for the UI / API
    def describe(self, rule: dict) -> dict:
        now = self._now()
        out = dict(rule)
        out["days_label"] = days_label(rule["days"])
        nxt = next_start(rule, now)
        out["next_run"] = nxt.isoformat(timespec="minutes") if nxt else None
        out["next_run_ts"] = nxt.timestamp() if nxt else None
        if rule.get("action") == "off":
            w = active_off(rule, now)
            woken = bool(w) and self._woken(rule, w)
            out["active"] = bool(w) and rule.get("enabled", True) and not woken
            out["woken"] = woken  # inside its window, but "Turn on now" ended it early
            out["active_until"] = w[1].isoformat(timespec="minutes") if w else None
        else:
            pl = self.store.find_graphic("playlist", rule.get("playlist"))
            out["playlist_name"] = pl["name"] if pl else None
            out["missing"] = pl is None
        return out

    def overview(self) -> dict:
        now = self._now()
        off = self.current_off(now)
        return {
            "now": now.isoformat(timespec="minutes"),
            "weekday": now.weekday(),
            "off": ({"rule": off[0]["id"], "until": off[2].isoformat(timespec="minutes")} if off else None),
            "rules": [self.describe(r) for r in self.store.list_schedules()],
        }
