"""Daily forecast from Open-Meteo (free, no API key).

A background thread refreshes the cache every ``weather.refresh_minutes``.
Token resolution only ever reads the cache, so it never blocks on the network.
The location can be set in config.yaml or from the dashboard (persisted in SQLite,
overriding the config).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Callable

from .config import WeatherConfig

log = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
LOCATION_KEY = "weather_location"

# WMO weather interpretation codes -> short sign-friendly text
WMO = {
    0: "Sunny", 1: "Mostly sunny", 2: "Partly cloudy", 3: "Cloudy",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light showers", 81: "Showers", 82: "Heavy showers",
    85: "Snow showers", 86: "Heavy snow showers",
    95: "T-storms", 96: "T-storms, hail", 99: "T-storms, hail",
}

_LATLON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def _http_get_json(url: str, params: dict, timeout: float = 10.0) -> dict:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": "alpha4200c-sign/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class WeatherError(RuntimeError):
    pass


class WeatherService:
    def __init__(self, cfg: WeatherConfig, store=None, fetch: Callable[[str, dict], dict] | None = None):
        self.cfg = cfg
        self.store = store
        self._fetch = fetch or _http_get_json
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.data: dict | None = None
        self.error: str | None = None
        self.location: dict | None = None  # {name, latitude, longitude}
        self.units = cfg.units
        self._load_location()

    # ------------------------------------------------------------ location
    def _load_location(self) -> None:
        saved = self.store.get(LOCATION_KEY) if self.store is not None else None
        if saved:
            self.location = {k: saved[k] for k in ("name", "latitude", "longitude")}
            self.units = saved.get("units", self.cfg.units)
        elif self.cfg.latitude is not None and self.cfg.longitude is not None:
            self.location = {
                "name": self.cfg.location or f"{self.cfg.latitude},{self.cfg.longitude}",
                "latitude": self.cfg.latitude,
                "longitude": self.cfg.longitude,
            }
        # a config `location` name without coordinates is geocoded on first refresh

    def geocode(self, query: str) -> dict:
        m = _LATLON_RE.match(query)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            return {"name": query.strip(), "latitude": lat, "longitude": lon}
        res = self._fetch(GEOCODE_URL, {"name": query.strip(), "count": 1, "language": "en", "format": "json"})
        results = res.get("results") or []
        if not results:
            raise WeatherError(f"location {query!r} not found")
        r = results[0]
        name = ", ".join(x for x in (r.get("name"), r.get("admin1"), r.get("country_code")) if x)
        return {"name": name, "latitude": r["latitude"], "longitude": r["longitude"]}

    def set_location(self, query: str | None = None, *, latitude: float | None = None,
                     longitude: float | None = None, name: str | None = None,
                     units: str | None = None) -> dict:
        """Blocking (geocodes + fetches). Call from a worker thread."""
        if latitude is not None and longitude is not None:
            loc = {"name": name or f"{latitude},{longitude}", "latitude": latitude, "longitude": longitude}
        elif query:
            loc = self.geocode(query)
        else:
            raise WeatherError("give a place name or latitude/longitude")
        with self._lock:
            self.location = loc
            if units:
                self.units = units
            self.data = None
        if self.store is not None:
            self.store.set(LOCATION_KEY, {**loc, "units": self.units})
        self.refresh()
        return self.snapshot()

    # ------------------------------------------------------------ fetching
    def refresh(self) -> None:
        """Fetch now (blocking). Errors are recorded, not raised."""
        try:
            if self.location is None:
                if not self.cfg.location:
                    with self._lock:
                        self.error = "no location set"
                    return
                self.location = self.geocode(self.cfg.location)
            loc = self.location
            res = self._fetch(
                FORECAST_URL,
                {
                    "latitude": loc["latitude"],
                    "longitude": loc["longitude"],
                    "current": "temperature_2m,weather_code",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "temperature_unit": self.units,
                    "timezone": "auto",
                    "forecast_days": 1,
                },
            )
            daily, current = res.get("daily", {}), res.get("current", {})

            def first(key):
                v = daily.get(key) or [None]
                return v[0]

            data = {
                "temp": _round(current.get("temperature_2m")),
                "current_conditions": WMO.get(current.get("weather_code"), "Unknown"),
                "high": _round(first("temperature_2m_max")),
                "low": _round(first("temperature_2m_min")),
                "conditions": WMO.get(first("weather_code"), "Unknown"),
                "rain": first("precipitation_probability_max"),
                "date": first("time"),
                "unit": "F" if self.units == "fahrenheit" else "C",
                "updated_at": time.time(),
            }
            with self._lock:
                self.data, self.error = data, None
            log.info("weather for %s: %s", loc["name"], data)
        except Exception as exc:
            with self._lock:
                self.error = f"fetch failed: {exc}"
            log.warning("weather refresh failed: %s", exc)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.refresh()
            # retry sooner after a failure
            wait = self.cfg.refresh_minutes * 60 if self.error is None else 120
            self._wake.wait(wait)
            self._wake.clear()

    def start(self) -> None:
        if not self.cfg.enabled or (self._thread and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._run, name="weather", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "enabled": self.cfg.enabled,
                "location": self.location,
                "units": self.units,
                "data": self.data,
                "error": self.error,
            }

    # ------------------------------------------------------------ for tokens
    def value(self, key: str) -> str:
        with self._lock:
            d = self.data
        if not d:
            return "--"
        if key == "forecast":
            text = f"{d['conditions']} Hi {d['high']} Lo {d['low']}"
            if d.get("rain") is not None and d["rain"] >= 20:
                text += f" Rain {d['rain']}%"
            return text
        v = d.get(key)
        return "--" if v is None else str(v)


def _round(v):
    return None if v is None else int(round(v))
