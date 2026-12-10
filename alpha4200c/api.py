"""FastAPI application: REST API + static dashboard."""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import Future
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, protocol
from .config import AppConfig, load_config
from .display import DisplayManager, Result
from .dynamic import TOKEN_NAMES, Resolver
from .models import AlertRequest, DisplayRequest, Preset, PresetIn
from .mqtt_bridge import MqttBridge
from .presets import DuplicateName, Store
from .sign import AlphaSign
from .transport import SerialLink
from .weather import WeatherError, WeatherService

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
WRITE_TIMEOUT = 20.0


@dataclass
class Services:
    cfg: AppConfig
    link: SerialLink
    sign: AlphaSign
    store: Store
    manager: DisplayManager
    mqtt: MqttBridge
    weather: WeatherService
    resolver: Resolver

    def status(self) -> dict:
        return {
            "version": __version__,
            "display": self.manager.snapshot(),
            "serial": self.link.status(),
            "mqtt": self.mqtt.status(),
            "weather": self.weather.snapshot(),
            "presets": [p.model_dump() for p in self.store.list_presets()],
            "limits": {
                "text_file_size": self.cfg.sign.text_file_size,
                "string_size": self.cfg.sign.string_size,
                "default_alert_seconds": self.cfg.sign.default_alert_seconds,
                "default_color": self.cfg.sign.default_color,
                "default_font": self.cfg.sign.default_font,
                "rotation_default_seconds": self.cfg.sign.rotation_default_seconds,
            },
        }


def build_services(cfg: AppConfig) -> Services:
    link = SerialLink(cfg.serial)
    sign = AlphaSign(link, cfg.sign, cfg.serial)
    store = Store(Path(cfg.data_dir) / "alpha4200c.db") if cfg.data_dir != ":memory:" else Store(":memory:")
    weather = WeatherService(cfg.weather, store)
    resolver = Resolver(weather)
    manager = DisplayManager(sign, cfg.sign, store, resolver)
    svc = Services(cfg, link, sign, store, manager, None, weather, resolver)  # type: ignore[arg-type]
    svc.mqtt = MqttBridge(cfg.mqtt, manager, store, svc.status)
    manager.add_listener(svc.mqtt.publish_status)
    link.on_reconnect = manager.reinit
    return svc


async def _wait(futs: list[Future]) -> list[str]:
    if not futs:
        return []
    try:
        return list(
            await asyncio.wait_for(asyncio.gather(*(asyncio.wrap_future(f) for f in futs)), WRITE_TIMEOUT)
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(504, "timed out waiting for serial write") from exc
    except Exception as exc:
        raise HTTPException(503, f"serial write failed: {exc}") from exc


class LocationIn(BaseModel):
    query: str | None = Field(None, max_length=200, description="place name, ZIP/postcode or 'lat,lon'")
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    name: str | None = Field(None, max_length=100)
    units: str | None = Field(None, pattern="^(fahrenheit|celsius)$")


class ResolveIn(BaseModel):
    texts: list[str | None] = Field(..., max_length=64)


def create_app(cfg: AppConfig | None = None, *, weather_fetch=None) -> FastAPI:
    cfg = cfg or load_config()
    svc = build_services(cfg)
    if weather_fetch is not None:  # tests inject a fake HTTP fetcher
        svc.weather._fetch = weather_fetch

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc.link.start()
        svc.weather.start()
        svc.manager.initialize()
        svc.manager.start_ticker()
        svc.mqtt.start()
        log.info("serial target: %s (%s)", svc.link.target, cfg.serial.port)
        yield
        svc.mqtt.stop()
        svc.weather.stop()
        svc.manager.shutdown()
        svc.link.stop()
        svc.store.close()

    app = FastAPI(title="Alpha 4200C Sign Controller", version=__version__, lifespan=lifespan)
    app.state.services = svc

    @app.exception_handler(protocol.ProtocolError)
    async def _protocol_error(request: Request, exc: protocol.ProtocolError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    async def _respond(result: Result) -> dict:
        targets = await _wait(result.futures)
        return {
            "ok": True,
            "deferred": result.deferred,
            "packets": len(targets),
            "target": svc.link.target if not targets else ("serial" if all(t == "serial" for t in targets) else "mock"),
            "display": svc.manager.snapshot(),
        }

    # ------------------------------------------------------------ UI
    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ------------------------------------------------------------ display
    @app.get("/api/status")
    async def status():
        return svc.status()

    @app.get("/api/catalog")
    async def catalog():
        return protocol.catalog()

    @app.post("/api/display")
    async def display(req: DisplayRequest):
        return await _respond(svc.manager.show(req, source="api"))

    @app.post("/api/alert")
    async def alert(req: AlertRequest):
        return await _respond(svc.manager.alert(req, source="api"))

    @app.delete("/api/alert")
    async def cancel_alert():
        result = svc.manager.cancel_alert()
        if result is None:
            raise HTTPException(404, "no active alert")
        return await _respond(result)

    @app.post("/api/clear")
    async def clear():
        return await _respond(svc.manager.clear(source="api"))

    @app.post("/api/reinit")
    async def reinit():
        """Re-send E$ memory allocation and redraw (after a sign power cycle)."""
        return await _respond(Result(svc.manager.reinit()))

    # ------------------------------------------------------------ dynamic content
    @app.post("/api/resolve")
    async def resolve(body: ResolveIn):
        """Resolve dynamic tokens ({date}, {days_until:12-25}, {forecast}...) as the Pi sees them now."""
        return {"texts": [svc.resolver.resolve(t) if t else t for t in body.texts], "tokens": list(TOKEN_NAMES)}

    @app.get("/api/weather")
    async def weather():
        return svc.weather.snapshot()

    @app.put("/api/weather/location")
    async def set_location(body: LocationIn):
        try:
            snap = await run_in_threadpool(
                svc.weather.set_location,
                body.query,
                latitude=body.latitude,
                longitude=body.longitude,
                name=body.name,
                units=body.units,
            )
        except WeatherError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"location lookup failed: {exc}") from exc
        await run_in_threadpool(svc.manager.refresh_dynamic)
        return snap

    @app.post("/api/weather/refresh")
    async def refresh_weather():
        await run_in_threadpool(svc.weather.refresh)
        await run_in_threadpool(svc.manager.refresh_dynamic)
        return svc.weather.snapshot()

    @app.get("/api/debug/packets")
    async def packets():
        return list(reversed(svc.link.history()))

    # ------------------------------------------------------------ presets
    @app.get("/api/presets", response_model=list[Preset])
    async def list_presets():
        return svc.store.list_presets()

    @app.post("/api/presets", response_model=Preset, status_code=201)
    async def create_preset(data: PresetIn):
        try:
            preset = svc.store.create_preset(data)
        except DuplicateName as exc:
            raise HTTPException(409, f"preset name {data.name!r} already exists") from exc
        svc.mqtt.publish_status()
        return preset

    @app.get("/api/presets/{preset_id}", response_model=Preset)
    async def get_preset(preset_id: int):
        preset = svc.store.get_preset(preset_id)
        if not preset:
            raise HTTPException(404, "preset not found")
        return preset

    @app.put("/api/presets/{preset_id}", response_model=Preset)
    async def update_preset(preset_id: int, data: PresetIn):
        try:
            preset = svc.store.update_preset(preset_id, data)
        except DuplicateName as exc:
            raise HTTPException(409, f"preset name {data.name!r} already exists") from exc
        if not preset:
            raise HTTPException(404, "preset not found")
        svc.mqtt.publish_status()
        return preset

    @app.delete("/api/presets/{preset_id}", status_code=204)
    async def delete_preset(preset_id: int):
        if not svc.store.delete_preset(preset_id):
            raise HTTPException(404, "preset not found")
        svc.mqtt.publish_status()

    @app.post("/api/presets/{preset_id}/show")
    async def show_preset(preset_id: int):
        preset = svc.store.get_preset(preset_id)
        if not preset:
            raise HTTPException(404, "preset not found")
        return await _respond(svc.manager.show(preset.request, source=f"preset:{preset.name}"))

    return app
