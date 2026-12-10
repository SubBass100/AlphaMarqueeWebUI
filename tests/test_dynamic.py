import datetime as dt

import pytest
from fastapi.testclient import TestClient

from alpha4200c.config import AppConfig, SerialConfig, SignConfig, WeatherConfig
from alpha4200c.display import DisplayManager
from alpha4200c.dynamic import Resolver, days_until, has_tokens
from alpha4200c.models import DisplayRequest
from alpha4200c.weather import FORECAST_URL, GEOCODE_URL, WeatherService

from .conftest import payloads

FORECAST = {
    "current": {"temperature_2m": 41.6, "weather_code": 3},
    "daily": {
        "time": ["2026-12-10"],
        "weather_code": [61],
        "temperature_2m_max": [45.4],
        "temperature_2m_min": [33.2],
        "precipitation_probability_max": [70],
    },
}
GEO = {"results": [{"name": "Chicago", "admin1": "Illinois", "country_code": "US", "latitude": 41.85, "longitude": -87.65}]}


def fake_fetch(url, params):
    return GEO if url == GEOCODE_URL else FORECAST


class Clock:
    def __init__(self, when):
        self.when = when

    def __call__(self):
        return self.when


@pytest.mark.parametrize(
    "today,arg,expected",
    [
        (dt.date(2026, 12, 10), "12-25", 15),
        (dt.date(2026, 12, 25), "12-25", 0),
        (dt.date(2026, 12, 26), "12-25", 364),  # rolls to next year
        (dt.date(2026, 12, 24), "2026-12-25", 1),
        (dt.date(2027, 1, 1), "2026-12-25", 0),  # fixed date in the past -> 0
        (dt.date(2026, 3, 1), "02-29", 730),  # next Feb 29 is 2028
    ],
)
def test_days_until(today, arg, expected):
    assert days_until(arg, today) == expected


def test_resolver_tokens():
    r = Resolver(now=Clock(dt.datetime(2026, 12, 24, 9, 5)))
    assert r.resolve("{days_until:12-25} {days_label:12-25} until Christmas") == "1 day until Christmas"
    assert r.resolve("{date}") == "Thu Dec 24"
    assert r.resolve("{date:%m/%d/%Y %H:%M}") == "12/24/2026 09:05"
    assert r.resolve("{days_since:2026-12-01}") == "23"
    assert Resolver(now=Clock(dt.datetime(2026, 12, 5, 14, 7))).resolve("{date} {date:%-m/%-d %-I:%M}") == "Sat Dec 5 12/5 2:07"
    assert r.resolve("{days_until:13-45}") == "??"
    assert r.resolve("{temp}") == "--"  # no weather service
    assert r.resolve("{{date}") == "{{date}"  # escaped, left for translate_tags
    assert r.resolve("{red}{date}") == "{red}Thu Dec 24"


def test_has_tokens():
    assert has_tokens("x {date} y")
    assert has_tokens("{days_until:12-25}")
    assert not has_tokens("{red}plain {time}")
    assert not has_tokens("{{date}")


def test_weather_service_parsing(store):
    w = WeatherService(WeatherConfig(), store, fetch=fake_fetch)
    snap = w.set_location("Chicago")
    assert snap["location"]["name"] == "Chicago, Illinois, US"
    d = snap["data"]
    assert (d["temp"], d["high"], d["low"], d["conditions"], d["rain"], d["unit"]) == (42, 45, 33, "Light rain", 70, "F")
    assert w.value("forecast") == "Light rain Hi 45 Lo 33 Rain 70%"
    # location persisted and reloaded
    assert WeatherService(WeatherConfig(), store, fetch=fake_fetch).location["latitude"] == 41.85


def test_weather_latlon_and_error(store):
    w = WeatherService(WeatherConfig(), store, fetch=lambda u, p: {"results": []} if u == GEOCODE_URL else FORECAST)
    assert w.geocode("40.7, -74.0")["latitude"] == 40.7
    with pytest.raises(Exception):
        w.geocode("Nowhereville")


def test_weather_fetch_failure_recorded(store):
    def boom(url, params):
        raise OSError("network down")

    w = WeatherService(WeatherConfig(latitude=1, longitude=2), store, fetch=boom)
    w.refresh()
    assert "network down" in w.error and w.value("temp") == "--"


def _manager(link, cfg, store, clock, weather=None):
    from alpha4200c.sign import AlphaSign

    return DisplayManager(AlphaSign(link, cfg.sign, cfg.serial), cfg.sign, store, Resolver(weather, now=clock))


def test_live_countdown_updates_only_when_day_changes(link, cfg, store):
    clock = Clock(dt.datetime(2026, 12, 10, 23, 59))
    m = _manager(link, cfg, store, clock)
    m.show(DisplayRequest(text="{days_until:12-25} days to Xmas", live=True, color="green"))
    assert payloads(link) == ["G115 days to Xmas", "AA\x1b b\x1c2\x101"]
    assert m.refresh_dynamic() == []  # same day: nothing sent
    clock.when = dt.datetime(2026, 12, 11, 0, 0)
    assert len(m.refresh_dynamic()) == 1
    assert payloads(link)[-1] == "G114 days to Xmas"  # zero-flicker string only
    snap = m.snapshot()
    assert snap["dynamic"] and snap["rendered"]["lines"] == ["14 days to Xmas"]
    assert snap["showing"]["lines"] == ["{days_until:12-25} days to Xmas"]
    m.shutdown()


def test_text_mode_dynamic_rewrites_only_on_change(link, cfg, store):
    clock = Clock(dt.datetime(2026, 12, 10, 12, 0))
    m = _manager(link, cfg, store, clock)
    m.show(DisplayRequest(text="{red}{date}", mode="rotate"))
    assert payloads(link)[-1] == "AA\x1b a\x1c3\x1c1Thu Dec 10"
    n = len(payloads(link))
    assert m.refresh_dynamic() == []
    clock.when = dt.datetime(2026, 12, 11, 0, 0)
    m.refresh_dynamic()
    assert payloads(link)[n:] == ["AA\x1b a\x1c3\x1c1Fri Dec 11"]
    m.shutdown()


def test_static_text_never_resent_by_ticker(manager, link):
    manager.show(DisplayRequest(text="static"))
    n = len(payloads(link))
    assert manager.refresh_dynamic() == []
    assert len(payloads(link)) == n


def test_explicit_send_always_writes(manager, link):
    manager.show(DisplayRequest(text="same"))
    manager.show(DisplayRequest(text="same"))
    assert payloads(link)[-2:] == ["AA\x1b b\x1c3same"] * 2


def test_weather_tokens_in_live(link, cfg, store):
    w = WeatherService(WeatherConfig(), store, fetch=fake_fetch)
    w.set_location("Chicago")
    m = _manager(link, cfg, store, Clock(dt.datetime(2026, 12, 10, 8, 0)), weather=w)
    m.show(DisplayRequest(layout="double", text="{date}", text2="{forecast}", live=True))
    assert payloads(link)[:2] == ["G1Thu Dec 10", "G2Light rain Hi 45 Lo 33 Rain 70%"]
    m.shutdown()


def test_api_weather_and_resolve(tmp_path):
    cfg = AppConfig(
        serial=SerialConfig(mode="mock", inter_packet_delay=0, allocate_delay=0),
        sign=SignConfig(restore_on_startup=False),
        data_dir=str(tmp_path),
    )
    from alpha4200c.api import create_app

    with TestClient(create_app(cfg, weather_fetch=fake_fetch)) as c:
        r = c.put("/api/weather/location", json={"query": "Chicago", "units": "celsius"})
        assert r.status_code == 200, r.text
        assert r.json()["units"] == "celsius" and r.json()["data"]["unit"] == "C"
        texts = c.post("/api/resolve", json={"texts": ["{conditions}", None, "{days_until:2000-01-01}"]}).json()["texts"]
        assert texts == ["Light rain", None, "0"]
        assert c.get("/api/status").json()["weather"]["location"]["name"].startswith("Chicago")
        r = c.post("/api/display", json={"text": "{temp}{unit}", "live": True})
        assert r.json()["display"]["rendered"]["lines"] == ["42C"]
