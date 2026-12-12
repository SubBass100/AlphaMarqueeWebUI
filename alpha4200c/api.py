"""FastAPI application: REST API + static dashboard."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from concurrent.futures import Future
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, protocol
from .config import AppConfig, load_config
from .display import DisplayManager, Result
from .dynamic import TOKEN_NAMES, Resolver
from . import graphics_format, imageimport
from .graphics import GraphicsLibrary
from .models import AlertRequest, DisplayRequest, IconIn, PlaylistIn, Preset, PresetIn, ScheduleIn
from .mqtt_bridge import MqttBridge
from .presets import DuplicateName, Store
from .scheduler import Scheduler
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
    scheduler: Scheduler = None  # type: ignore[assignment]

    def status(self) -> dict:
        return {
            "version": __version__,
            "display": self.manager.snapshot(),
            "serial": self.link.status(),
            "mqtt": self.mqtt.status(),
            "weather": self.weather.snapshot(),
            "storage": {"db_path": str(Path(self.cfg.data_dir) / "alpha4200c.db")},
            "presets": [p.model_dump() for p in self.store.list_presets()],
            "playlists": [{"id": g["id"], "name": g["name"]} for g in self.store.list_graphics("playlist")],
            "recent": self.store.list_recent(),
            "limits": {
                "text_file_size": self.cfg.sign.text_file_size,
                "string_size": self.cfg.sign.string_size,
                "default_alert_seconds": self.cfg.sign.default_alert_seconds,
                "default_color": self.cfg.sign.default_color,
                "default_font": self.cfg.sign.default_font,
                "rotation_default_seconds": self.cfg.sign.rotation_default_seconds,
                "baudrate": self.cfg.serial.baudrate,
                "icon_pool_size": len(self.sign.icon_labels),
                "anim_pool_size": len(self.sign.anim_labels),
                "anim_frame_width": self.cfg.sign.anim_frame_width,
                "anim_frame_height": self.cfg.sign.anim_frame_height,
                "picture_upload_blanks": self.cfg.sign.picture_upload_blanks,
            },
            "timing": self.manager.timing(),
        }


def build_services(cfg: AppConfig) -> Services:
    link = SerialLink(cfg.serial)
    sign = AlphaSign(link, cfg.sign, cfg.serial)
    store = Store(Path(cfg.data_dir) / "alpha4200c.db") if cfg.data_dir != ":memory:" else Store(":memory:")
    weather = WeatherService(cfg.weather, store)
    resolver = Resolver(weather)
    graphics = GraphicsLibrary(store)
    manager = DisplayManager(sign, cfg.sign, store, resolver, graphics)
    svc = Services(cfg, link, sign, store, manager, None, weather, resolver)  # type: ignore[arg-type]
    svc.mqtt = MqttBridge(cfg.mqtt, manager, store, svc.status)
    manager.add_listener(svc.mqtt.publish_status)
    link.on_reconnect = manager.reinit
    svc.scheduler = Scheduler(store, manager)
    return svc


async def _wait(futs: list[Future]) -> tuple[list[str], int]:
    """(targets of the writes that finished, number still queued).

    Writes keep going in the background: a big animation is tens of seconds
    of picture uploads at 9600 baud, so after WRITE_TIMEOUT the request
    answers with what is still pending instead of failing.
    """
    if not futs:
        return [], 0
    wrapped = [asyncio.wrap_future(f) for f in futs]
    done, pending = await asyncio.wait(wrapped, timeout=WRITE_TIMEOUT)
    for f in pending:  # don't cancel the serial write, just stop waiting
        f.add_done_callback(lambda fut: fut.exception() if not fut.cancelled() else None)
    targets = []
    for f in wrapped:
        if f in done:
            exc = f.exception()
            if exc is not None:
                raise HTTPException(503, f"serial write failed: {exc}") from exc
            targets.append(f.result())
    return targets, len(pending)


class LocationIn(BaseModel):
    query: str | None = Field(None, max_length=200, description="place name, ZIP/postcode or 'lat,lon'")
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    name: str | None = Field(None, max_length=100)
    units: str | None = Field(None, pattern="^(fahrenheit|celsius)$")


DRAFT_KEY = "ui_draft"
MAX_DRAFT_BYTES = 2 * 1024 * 1024  # the animation builder keeps its frames in the draft


class BackupIn(BaseModel):
    version: int = 1
    presets: list[PresetIn] = Field(default_factory=list, max_length=500)
    draft: dict | None = None
    recent: list[dict] | None = Field(None, max_length=100)
    weather_location: dict | None = None
    sign_timing: dict | None = None
    icons: list[dict] | None = Field(None, max_length=1000)
    animations: list[dict] | None = Field(None, max_length=1000)
    playlists: list[dict] | None = Field(None, max_length=1000)
    schedules: list[dict] | None = Field(None, max_length=1000)


class ImageIn(BaseModel):
    """A GIF/PNG (base64 or data: URL) to turn into an alpha-anim document."""

    data: str = Field(..., max_length=12 * 1024 * 1024)
    kind: Literal["animation", "icon"] = "animation"
    width: int = Field(200, ge=1, le=200)
    height: int = Field(16, ge=1, le=16)
    x: int = Field(0, ge=0, le=199)
    y: int = Field(0, ge=0, le=15)
    fit: Literal["fit", "fill", "stretch"] = "fit"
    scale: float = Field(1.0, ge=0.1, le=10)
    offset_x: int = Field(0, ge=-400, le=400)
    offset_y: int = Field(0, ge=-64, le=64)
    threshold: int = Field(60, ge=0, le=255)
    invert: bool = False
    max_frames: int = Field(64, ge=1, le=64)
    repeat: int = Field(0, ge=0, le=100)
    name: str | None = Field(None, max_length=60)


class TimingIn(BaseModel):
    hold_seconds: float | None = Field(None, ge=0.5, le=60)
    transition_seconds: float | None = Field(None, ge=0, le=60)
    nohold_seconds: float | None = Field(None, ge=0.02, le=10)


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
        svc.scheduler.start()  # first tick now: blank if inside an off period, catch up a missed playlist
        svc.mqtt.start()
        log.info("serial target: %s (%s)", svc.link.target, cfg.serial.port)
        yield
        svc.mqtt.stop()
        svc.scheduler.stop()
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
        targets, pending = await _wait(result.futures)
        return {
            "ok": True,
            "deferred": result.deferred,
            "packets": len(targets) + pending,
            "pending": pending,  # still uploading (big animations); the sign shows it when done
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
        result = svc.manager.show(req, source="api")
        # remember it (only non-default fields, so equal messages de-duplicate)
        await run_in_threadpool(svc.store.add_recent, req.model_dump(exclude_none=True, exclude_defaults=True))
        return await _respond(result)

    @app.post("/api/playlist/plan")
    async def playlist_plan(req: DisplayRequest):
        """Dry run: which path (seamless / sign-run / Pi-switched) these pages would take, and why."""
        return await run_in_threadpool(svc.manager.plan_playlist, req)

    # ------------------------------------------------------------ persistence
    @app.get("/api/draft")
    async def get_draft():
        """The dashboard's unsaved work (editor, playlist, alert fields)."""
        return svc.store.get(DRAFT_KEY) or {}

    @app.put("/api/draft")
    async def put_draft(request: Request):
        raw = await request.body()
        if len(raw) > MAX_DRAFT_BYTES:
            raise HTTPException(413, "draft too large")
        try:
            draft = json.loads(raw or b"{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(422, "draft must be JSON") from exc
        if not isinstance(draft, dict):
            raise HTTPException(422, "draft must be a JSON object")
        await run_in_threadpool(svc.store.set, DRAFT_KEY, draft)
        return {"ok": True}

    @app.get("/api/recent")
    async def recent():
        return svc.store.list_recent()

    @app.delete("/api/recent", status_code=204)
    async def clear_recent():
        svc.store.clear_recent()

    @app.get("/api/backup")
    async def backup():
        """Everything you've created, as one JSON file (presets, draft, recent, weather)."""
        loc = svc.weather.snapshot()
        data = {
            "version": 1,
            "created_at": time.time(),
            "presets": [p.model_dump(include={"name", "description", "request"}) for p in svc.store.list_presets()],
            "draft": svc.store.get(DRAFT_KEY),
            "recent": svc.store.list_recent(),
            "weather_location": ({**loc["location"], "units": loc["units"]} if loc["location"] else None),
            "last_state": svc.manager.snapshot()["base"],
            "sign_timing": svc.manager.timing(),
            "icons": [{"name": g["name"], "data": g["data"]} for g in svc.store.list_graphics("icon")],
            "animations": [{"name": g["name"], "data": g["data"]} for g in svc.store.list_graphics("animation")],
            "playlists": [{"name": g["name"], "pages": g["data"]["pages"]} for g in svc.store.list_graphics("playlist")],
            # playlist by name, so a restore on a new database links up again
            "schedules": [_schedule_export(r) for r in svc.store.list_schedules()],
        }
        stamp = time.strftime("%Y%m%d-%H%M")
        return Response(
            json.dumps(data, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="alpha4200c-backup-{stamp}.json"'},
        )

    @app.post("/api/backup")
    async def restore(body: BackupIn):
        """Restore a backup. Presets are merged by name (same name = replaced)."""
        recent = []
        for item in body.recent or []:
            try:
                req = DisplayRequest.model_validate(item.get("request", {}))
            except Exception:
                continue
            recent.append({"request": req.model_dump(exclude_none=True), "ts": item.get("ts", time.time())})
        for p in body.presets:
            svc.store.upsert_preset(p)
        if body.draft is not None:
            svc.store.set(DRAFT_KEY, body.draft)
        if body.recent is not None:
            svc.store.set(svc.store.RECENT_KEY, recent[: svc.store.RECENT_MAX])
        wl = body.weather_location
        if wl and wl.get("latitude") is not None and wl.get("longitude") is not None:
            await run_in_threadpool(
                svc.weather.set_location,
                latitude=float(wl["latitude"]), longitude=float(wl["longitude"]),
                name=wl.get("name"), units=wl.get("units") if wl.get("units") in ("fahrenheit", "celsius") else None,
            )
        restored_graphics = 0
        for item in body.icons or []:
            try:
                ic = IconIn(name=item.get("name", ""), rows=(item.get("data") or {}).get("rows", []))
            except Exception:
                continue
            svc.store.upsert_graphic("icon", ic.name, {"rows": ic.rows})
            restored_graphics += 1
        for item in body.animations or []:
            name, data = str(item.get("name", "")).strip(), item.get("data")
            if not name or name.isdigit() or not isinstance(data, dict):
                continue
            try:  # re-validate: a hand-edited backup must not break rendering
                norm = graphics_format.validate(graphics_format.to_document(name, "animation", data))
            except (graphics_format.FormatError, KeyError, TypeError):
                continue
            norm.pop("warnings", None)
            norm.pop("name", None)
            svc.store.upsert_graphic("animation", name, norm)
            restored_graphics += 1
        for item in body.playlists or []:
            try:
                pl = PlaylistIn.model_validate(item)
            except Exception:
                continue
            svc.store.upsert_graphic("playlist", pl.name, {"pages": _pages_json(pl)})
            restored_graphics += 1
        existing = {_schedule_key(r) for r in svc.store.list_schedules()}
        for item in body.schedules or []:
            try:
                data = _schedule_data(ScheduleIn.model_validate(item))
            except Exception:
                continue  # e.g. its playlist isn't in this backup
            if _schedule_key(data) not in existing:
                svc.store.create_schedule(data)
                existing.add(_schedule_key(data))
        st = body.sign_timing
        if isinstance(st, dict):
            try:
                t = TimingIn.model_validate(st)
                await run_in_threadpool(
                    svc.manager.set_timing, t.hold_seconds, t.transition_seconds, t.nohold_seconds
                )
            except Exception:
                pass
        svc.mqtt.publish_status()
        return {"ok": True, "presets": len(body.presets), "recent": len(recent), "draft": body.draft is not None,
                "graphics": restored_graphics}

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

    # ------------------------------------------------------------ alpha-anim format
    async def _json_body(request: Request, limit: int = 4 * 1024 * 1024):
        raw = await request.body()
        if len(raw) > limit:
            raise HTTPException(413, "document too large")
        try:
            return json.loads(raw or b"null")
        except json.JSONDecodeError as exc:
            raise HTTPException(422, f"not valid JSON: {exc}") from exc

    def _validated(doc) -> dict:
        """alpha-anim document -> validation report with a baked preview."""
        try:
            norm = graphics_format.validate(doc)
        except graphics_format.FormatError as exc:
            return {"ok": False, "errors": exc.errors, "warnings": []}
        warnings = norm.pop("warnings", [])
        st = graphics_format.stats(norm, svc.cfg.serial.baudrate, svc.cfg.serial.wakeup_nuls)
        sign = svc.manager.anim_report(norm) if norm["kind"] == "animation" else None
        return {
            "ok": True, "errors": [], "warnings": warnings, "normalized": norm, "stats": st, "sign": sign,
            "preview": {
                "width": norm["width"], "height": norm["height"], "x": norm["x"], "y": norm["y"],
                "frames": graphics_format.bake(norm), "delays": [f["delay_ms"] for f in norm["frames"]],
                "area_text": graphics_format.area_text(norm),
            },
        }

    @app.post("/api/graphics/import-image")
    async def import_image(body: ImageIn):
        """GIF/PNG -> alpha-anim document (with the same report as validate). Saves nothing."""
        if body.kind == "icon" and (body.width > 16 or body.height > 16):
            raise HTTPException(422, "icons are at most 16x16")
        opts = imageimport.Options(
            width=body.width, height=body.height, fit=body.fit, scale=body.scale,
            offset_x=body.offset_x, offset_y=body.offset_y, threshold=body.threshold,
            invert=body.invert, max_frames=body.max_frames,
        )
        try:
            raw = imageimport.decode_base64(body.data)
            doc, warnings = await run_in_threadpool(
                imageimport.to_document, raw, opts, kind=body.kind, x=body.x, y=body.y,
                name=body.name, repeat=body.repeat,
            )
        except imageimport.ImageImportError as exc:
            raise HTTPException(422, str(exc)) from exc
        out = _validated(doc)
        out["warnings"] = [{"path": "image", "message": w} for w in warnings] + out.get("warnings", [])
        return out

    @app.post("/api/graphics/validate")
    async def validate_graphic(request: Request):
        """Check an alpha-anim document (docs/animation-format.md). Saves nothing."""
        return _validated(await _json_body(request))

    # ------------------------------------------------------------ animations
    def _anim_data(doc) -> tuple[str, dict]:
        """Validated (name, normalized document) or a 422 listing every error."""
        if isinstance(doc, dict) and "kind" not in doc:
            doc = {**doc, "kind": "animation"}
        try:
            norm = graphics_format.validate(doc)
        except graphics_format.FormatError as exc:
            raise HTTPException(422, {"message": "invalid alpha-anim document", "errors": exc.errors}) from exc
        if norm["kind"] != "animation":
            raise HTTPException(422, "this is an icon document: save it with POST /api/icons")
        name = str(norm.pop("name", "") or "").strip()
        if not name or name.isdigit():
            raise HTTPException(422, "the animation needs a \"name\" (not just digits)")
        norm.pop("warnings", None)
        return name, norm

    def _anim_summary(g: dict) -> dict:
        d = g["data"]
        return {
            "id": g["id"], "name": g["name"], "width": d["width"], "height": d["height"],
            "x": d.get("x", 0), "y": d.get("y", 0), "frames": len(d["frames"]),
            "repeat": d.get("repeat", 0), "cycle_ms": sum(f["delay_ms"] for f in d["frames"]),
            "thumb": d["frames"][0]["rows"], "updated_at": g.get("updated_at"),
        }

    @app.get("/api/animations")
    async def list_animations():
        """Saved animations (summary + first frame; GET one for all frames)."""
        return [_anim_summary(g) for g in svc.store.list_graphics("animation")]

    @app.post("/api/animations", status_code=201)
    async def create_animation(request: Request):
        """Body: an alpha-anim document with a "name" (docs/animation-format.md)."""
        name, norm = _anim_data(await _json_body(request))
        try:
            g = svc.store.create_graphic("animation", name, norm)
        except DuplicateName as exc:
            raise HTTPException(409, str(exc)) from exc
        return {**g, "sign": svc.manager.anim_report(norm)}

    @app.get("/api/animations/{gid}")
    async def get_animation(gid: int):
        g = svc.store.get_graphic("animation", gid)
        if not g:
            raise HTTPException(404, "animation not found")
        return {**g, "sign": svc.manager.anim_report(g["data"])}

    @app.get("/api/animations/{gid}/export")
    async def export_animation(gid: int):
        """The animation as a portable alpha-anim document."""
        g = svc.store.get_graphic("animation", gid)
        if not g:
            raise HTTPException(404, "animation not found")
        return graphics_format.to_document(g["name"], "animation", g["data"])

    @app.put("/api/animations/{gid}")
    async def update_animation(gid: int, request: Request):
        name, norm = _anim_data(await _json_body(request))
        try:
            g = svc.store.update_graphic("animation", gid, name, norm)
        except DuplicateName as exc:
            raise HTTPException(409, str(exc)) from exc
        if not g:
            raise HTTPException(404, "animation not found")
        await _respond(Result(await run_in_threadpool(svc.manager.redraw)))
        return {**g, "sign": svc.manager.anim_report(norm)}

    @app.delete("/api/animations/{gid}", status_code=204)
    async def delete_animation(gid: int):
        if not svc.store.delete_graphic("animation", gid):
            raise HTTPException(404, "animation not found")

    # ------------------------------------------------------------ icons
    @app.get("/api/icons/builtin")
    async def builtin_icons():
        """Built-in icons with their 16x16, 8x8 and 7x7 pixel rows."""
        return svc.manager.graphics.icon_catalog()["builtin"]

    @app.get("/api/icons")
    async def list_icons():
        return svc.store.list_graphics("icon")

    @app.post("/api/icons", status_code=201)
    async def create_icon(body: IconIn):
        try:
            g = svc.store.create_graphic("icon", body.name, {"rows": body.rows})
        except DuplicateName as exc:
            raise HTTPException(409, str(exc)) from exc
        svc.mqtt.publish_status()
        return g

    @app.get("/api/icons/{gid}")
    async def get_icon(gid: int):
        g = svc.store.get_graphic("icon", gid)
        if not g:
            raise HTTPException(404, "icon not found")
        return g

    @app.put("/api/icons/{gid}")
    async def update_icon(gid: int, body: IconIn):
        try:
            g = svc.store.update_graphic("icon", gid, body.name, {"rows": body.rows})
        except DuplicateName as exc:
            raise HTTPException(409, str(exc)) from exc
        if not g:
            raise HTTPException(404, "icon not found")
        # an icon on screen changed: redraw (only the changed picture is uploaded)
        await _respond(Result(await run_in_threadpool(svc.manager.redraw)))
        return g

    @app.delete("/api/icons/{gid}", status_code=204)
    async def delete_icon(gid: int):
        if not svc.store.delete_graphic("icon", gid):
            raise HTTPException(404, "icon not found")

    @app.get("/api/sign/timing")
    async def get_timing():
        """The sign's own pause per page, used to time play-once playlists."""
        return svc.manager.timing()

    @app.put("/api/sign/timing")
    async def put_timing(body: TimingIn):
        return await run_in_threadpool(
            svc.manager.set_timing, body.hold_seconds, body.transition_seconds, body.nohold_seconds
        )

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

    # ------------------------------------------------------------ saved playlists
    def _pages_json(pl: PlaylistIn) -> list[dict]:
        return [p.model_dump(exclude_none=True) for p in pl.pages]

    def _playlist_out(g: dict) -> dict:
        pages = g["data"]["pages"]
        return {"id": g["id"], "name": g["name"], "pages": pages, "count": len(pages),
                "updated_at": g["updated_at"],
                "schedules": [r["id"] for r in svc.store.list_schedules() if str(r.get("playlist")) == str(g["id"])]}

    def _find_playlist(ref) -> dict:
        g = svc.store.find_graphic("playlist", ref)
        if not g:
            raise HTTPException(404, f"no saved playlist {ref!r}")
        return g

    @app.get("/api/playlists")
    async def list_playlists():
        return [_playlist_out(g) for g in svc.store.list_graphics("playlist")]

    @app.post("/api/playlists", status_code=201)
    async def create_playlist(body: PlaylistIn):
        """Save a named playlist: {"name": "Morning", "pages": [...]} (same pages as /api/display)."""
        try:
            g = svc.store.create_graphic("playlist", body.name, {"pages": _pages_json(body)})
        except DuplicateName as exc:
            raise HTTPException(409, f"a playlist named {body.name!r} already exists") from exc
        svc.mqtt.publish_status()
        return _playlist_out(g)

    @app.get("/api/playlists/{ref}")
    async def get_playlist(ref: str):
        """By id or name."""
        return _playlist_out(_find_playlist(ref))

    @app.put("/api/playlists/{gid}")
    async def update_playlist(gid: int, body: PlaylistIn):
        try:
            g = svc.store.update_graphic("playlist", gid, body.name, {"pages": _pages_json(body)})
        except DuplicateName as exc:
            raise HTTPException(409, f"a playlist named {body.name!r} already exists") from exc
        if not g:
            raise HTTPException(404, "playlist not found")
        svc.mqtt.publish_status()
        return _playlist_out(g)

    @app.delete("/api/playlists/{gid}", status_code=204)
    async def delete_playlist(gid: int):
        """Schedule rules that use it stay, and report the playlist as deleted."""
        if not svc.store.delete_graphic("playlist", gid):
            raise HTTPException(404, "playlist not found")
        svc.mqtt.publish_status()

    @app.post("/api/playlists/{ref}/show")
    async def show_playlist(ref: str):
        """Show a saved playlist (by id or name) on the sign."""
        g = _find_playlist(ref)
        req = DisplayRequest(pages=g["data"]["pages"])
        result = svc.manager.show(req, source=f"playlist:{g['name']}")
        await run_in_threadpool(svc.store.add_recent, req.model_dump(exclude_none=True, exclude_defaults=True))
        return await _respond(result)

    # ------------------------------------------------------------ schedule
    def _schedule_data(body: ScheduleIn) -> dict:
        data = body.model_dump()
        if body.action == "playlist":
            g = svc.store.find_graphic("playlist", body.playlist)
            if not g:
                raise HTTPException(422, f"no saved playlist {body.playlist!r}")
            data["playlist"] = g["id"]  # by id: renaming the playlist doesn't break the rule
        data.update(last_run=None, last_error=None)
        return data

    def _schedule_key(r: dict) -> tuple:
        return (r.get("action", "playlist"), str(r.get("playlist")), tuple(r["days"]), r["time"], r.get("until"))

    def _schedule_export(r: dict) -> dict:
        out = {k: r.get(k) for k in ("action", "days", "time", "until", "enabled", "name")}
        if r.get("action", "playlist") == "playlist":
            g = svc.store.find_graphic("playlist", r.get("playlist"))
            out["playlist"] = g["name"] if g else r.get("playlist")
        return out

    @app.get("/api/schedules")
    async def list_schedules():
        """Rules with next run, plus the Pi's clock and whether an off period is active."""
        return svc.scheduler.overview()

    @app.post("/api/schedules", status_code=201)
    async def create_schedule(body: ScheduleIn):
        r = svc.store.create_schedule(_schedule_data(body))
        await run_in_threadpool(svc.scheduler.tick)  # an off period that covers now starts at once
        return svc.scheduler.describe(svc.store.get_schedule(r["id"]))

    @app.put("/api/schedules/{sid}")
    async def update_schedule(sid: int, body: ScheduleIn):
        old = svc.store.get_schedule(sid)
        if not old:
            raise HTTPException(404, "schedule rule not found")
        data = _schedule_data(body)
        if _schedule_key(old) == _schedule_key(data):  # only renamed / toggled: keep its history
            data.update(last_run=old.get("last_run"), last_error=old.get("last_error"))
        svc.store.update_schedule(sid, data)
        await run_in_threadpool(svc.scheduler.tick)
        return svc.scheduler.describe(svc.store.get_schedule(sid))

    @app.delete("/api/schedules/{sid}", status_code=204)
    async def delete_schedule(sid: int):
        if not svc.store.delete_schedule(sid):
            raise HTTPException(404, "schedule rule not found")
        await run_in_threadpool(svc.scheduler.tick)  # deleting the active off period turns the sign back on

    @app.post("/api/schedules/{sid}/run")
    async def run_schedule(sid: int):
        """Run a playlist rule now (also a good test)."""
        r = svc.store.get_schedule(sid)
        if not r:
            raise HTTPException(404, "schedule rule not found")
        if r.get("action") == "off":
            raise HTTPException(422, "off periods follow the clock; use /api/schedules/wake to end one early")
        err = await run_in_threadpool(svc.scheduler.run_rule, r)
        if err:
            raise HTTPException(422, err)
        return await _respond(Result([]))

    @app.post("/api/schedules/wake")
    async def wake():
        """End the current off period early (the sign shows its message again until the next off period)."""
        woke = await run_in_threadpool(svc.scheduler.wake)
        return {"ok": True, "woke": woke, "display": svc.manager.snapshot()}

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
