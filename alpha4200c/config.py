"""Configuration: defaults < config.yaml < .env < environment (ALPHA_<SECTION>_<KEY>)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

log = logging.getLogger(__name__)


class SerialConfig(BaseModel):
    port: str = "/dev/ttyUSB0"
    baudrate: int = 9600
    mode: Literal["auto", "serial", "mock"] = "auto"
    wakeup_nuls: int = Field(5, ge=5, le=64)
    inter_packet_delay: float = Field(0.15, ge=0)
    allocate_delay: float = Field(1.5, ge=0)
    reconnect_interval: float = Field(5.0, gt=0)
    write_timeout: float = Field(3.0, gt=0)


class SignConfig(BaseModel):
    type_code: str = Field("Z", min_length=1, max_length=1)
    address: str = Field("00", min_length=2, max_length=2)
    text_file_size: int = Field(1024, ge=64, le=0xFFFF)
    string_size: int = Field(64, ge=1, le=125)
    allocate_on_startup: bool = True
    restore_on_startup: bool = True
    startup_message: str = ""
    default_color: str | None = "amber"
    default_font: str | None = None
    default_alert_seconds: int = Field(15, ge=1, le=3600)
    persist_interval: float = Field(15.0, ge=1)
    dynamic_refresh_seconds: float = Field(20.0, ge=1)
    rotation_default_seconds: float = Field(5.0, ge=1, le=3600)
    string_pool_size: int = Field(8, ge=0, le=20)  # extra STRING files for blank-free rotations
    # How long the sign itself pauses on a page before moving on (its built-in
    # hold time) and roughly how long a transition takes. Used to time
    # "play transition once" playlists, which the sign runs on its own.
    # Measure with the dashboard's Sign timing test; the dashboard value wins.
    hold_seconds: float = Field(4.0, ge=0.5, le=60)
    transition_seconds: float = Field(1.0, ge=0, le=60)
    # how long a no-hold page (\x09) stays up: the shortest animation frame
    # the sign can show (unverified default; measure it with the dashboard)
    nohold_seconds: float = Field(0.25, ge=0.02, le=10)
    # how long an animation with a repeat count keeps its last frame when it
    # is shown on its own and the document sets no hold_last_ms
    anim_hold_last_seconds: float = Field(10.0, ge=1, le=3600)
    # SMALL DOTS PICTURE pools, allocated at startup (0 = none; both 0 gives
    # exactly the allocation of earlier versions). Labels O..Z then a..u (33).
    icon_pool_size: int = Field(8, ge=0, le=33)  # 16x16 icon files
    anim_pool_size: int = Field(0, ge=0, le=33)  # animation frame files (off until enabled)
    anim_frame_width: int = Field(200, ge=1, le=255)
    anim_frame_height: int = Field(16, ge=1, le=31)
    # Assume uploading a picture that is on screen makes the sign blank or
    # glitch (unverified). Set false once send_raw.py --icon-test shows it doesn't:
    # icons can then be swapped in place in blank-free playlists.
    picture_upload_blanks: bool = True

    @model_validator(mode="after")
    def _v_pools(self):
        if self.icon_pool_size + self.anim_pool_size > 33:
            raise ValueError("icon_pool_size + anim_pool_size must be at most 33 (picture labels O..Z, a..u)")
        return self


class MqttConfig(BaseModel):
    enabled: bool = False
    host: str = "localhost"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    base_topic: str = "alpha4200c"
    client_id: str | None = None
    tls: bool = False
    keepalive: int = 60


class WeatherConfig(BaseModel):
    enabled: bool = True
    location: str | None = None  # place name, geocoded via Open-Meteo
    latitude: float | None = None
    longitude: float | None = None
    units: Literal["fahrenheit", "celsius"] = "fahrenheit"
    refresh_minutes: float = Field(30.0, ge=5)


class WebConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8080


class AppConfig(BaseModel):
    serial: SerialConfig = SerialConfig()
    sign: SignConfig = SignConfig()
    mqtt: MqttConfig = MqttConfig()
    weather: WeatherConfig = WeatherConfig()
    web: WebConfig = WebConfig()
    data_dir: str = "./data"
    log_level: str = "INFO"


PROJECT_DIR = Path(__file__).resolve().parents[1]

_SECTIONS = ("serial", "sign", "mqtt", "weather", "web")


def _env_overrides(env: dict[str, str]) -> dict:
    """Collect ALPHA_<SECTION>_<KEY> and ALPHA_DATA_DIR / ALPHA_LOG_LEVEL."""
    out: dict = {}
    for section in _SECTIONS:
        model = AppConfig.model_fields[section].annotation
        for field in model.model_fields:  # type: ignore[union-attr]
            key = f"ALPHA_{section}_{field}".upper()
            if key in env:
                val: str | None = env[key]
                if val == "" and field in ("username", "password", "client_id", "default_font", "location", "latitude", "longitude"):
                    val = None
                out.setdefault(section, {})[field] = val
    for field in ("data_dir", "log_level"):
        key = f"ALPHA_{field}".upper()
        if key in env:
            out[field] = env[key]
    return out


def _merge(base: dict, extra: dict) -> dict:
    merged = dict(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config(path: str | os.PathLike | None = None, *, use_env: bool = True) -> AppConfig:
    if use_env:
        try:
            from dotenv import load_dotenv

            load_dotenv(override=False)
        except ImportError:  # pragma: no cover
            pass

    path = path or os.environ.get("ALPHA_CONFIG") or "config.yaml"
    data: dict = {}
    p = Path(path)
    if p.is_file():
        data = yaml.safe_load(p.read_text()) or {}
        log.info("loaded config from %s", p)
    else:
        log.info("no config file at %s, using defaults + environment", p)

    if use_env:
        data = _merge(data, _env_overrides(dict(os.environ)))
    cfg = AppConfig.model_validate(data)
    # A relative data_dir is anchored to the config file's folder (or the project
    # folder), never to whatever directory the service happened to start in, so
    # presets and drafts are found again after a reboot, update or manual run.
    if cfg.data_dir != ":memory:" and not Path(cfg.data_dir).expanduser().is_absolute():
        base = p.resolve().parent if p.is_file() else PROJECT_DIR
        cfg.data_dir = str((base / cfg.data_dir).resolve())
    else:
        cfg.data_dir = str(Path(cfg.data_dir).expanduser()) if cfg.data_dir != ":memory:" else cfg.data_dir
    return cfg
