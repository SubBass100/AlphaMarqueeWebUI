"""SQLite persistence: saved presets + a tiny key/value table (last display state)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .models import Preset, PresetIn

_SCHEMA = """
CREATE TABLE IF NOT EXISTS presets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    request     TEXT NOT NULL,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS graphics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,          -- 'icon' | 'animation'
    name        TEXT NOT NULL,
    data        TEXT NOT NULL,          -- JSON (icon: {rows}; animation: alpha-anim document)
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS graphics_kind_name ON graphics(kind, name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS schedules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    data        TEXT NOT NULL,          -- JSON {playlist (id), days, time, enabled, name, last_run, last_error}
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class DuplicateName(ValueError):
    pass


class Store:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ----------------------------------------------------------- presets
    @staticmethod
    def _row(row: sqlite3.Row) -> Preset:
        return Preset(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            request=json.loads(row["request"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_presets(self) -> list[Preset]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM presets ORDER BY name COLLATE NOCASE").fetchall()
        return [self._row(r) for r in rows]

    def get_preset(self, preset_id: int) -> Preset | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM presets WHERE id=?", (preset_id,)).fetchone()
        return self._row(row) if row else None

    def find_preset(self, key: str) -> Preset | None:
        """Lookup by numeric id or case-insensitive name (used by MQTT)."""
        if key.isdigit():
            found = self.get_preset(int(key))
            if found:
                return found
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM presets WHERE name = ? COLLATE NOCASE", (key,)
            ).fetchone()
        return self._row(row) if row else None

    def create_preset(self, data: PresetIn) -> Preset:
        now = time.time()
        try:
            with self._lock:
                cur = self._db.execute(
                    "INSERT INTO presets(name, description, request, created_at, updated_at)"
                    " VALUES (?,?,?,?,?)",
                    (data.name, data.description, data.request.model_dump_json(exclude_none=True), now, now),
                )
                self._db.commit()
                new_id = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise DuplicateName(data.name) from exc
        return self.get_preset(new_id)  # type: ignore[arg-type]

    def update_preset(self, preset_id: int, data: PresetIn) -> Preset | None:
        try:
            with self._lock:
                cur = self._db.execute(
                    "UPDATE presets SET name=?, description=?, request=?, updated_at=? WHERE id=?",
                    (data.name, data.description, data.request.model_dump_json(exclude_none=True), time.time(), preset_id),
                )
                self._db.commit()
        except sqlite3.IntegrityError as exc:
            raise DuplicateName(data.name) from exc
        return self.get_preset(preset_id) if cur.rowcount else None

    def delete_preset(self, preset_id: int) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM presets WHERE id=?", (preset_id,))
            self._db.commit()
        return cur.rowcount > 0

    def upsert_preset(self, data: PresetIn) -> Preset:
        """Create, or update the preset with the same name (used by restore)."""
        existing = self.find_preset(data.name)
        if existing and existing.name.lower() == data.name.lower():
            return self.update_preset(existing.id, data)  # type: ignore[return-value]
        return self.create_preset(data)

    # ---------------------------------------------------------------- recent
    RECENT_KEY = "recent"
    RECENT_MAX = 20

    def list_recent(self) -> list[dict]:
        return self.get(self.RECENT_KEY) or []

    def add_recent(self, request: dict) -> None:
        """Remember a sent message (newest first, de-duplicated).

        Consecutive live updates collapse into one entry, so typing with
        "Live while typing" doesn't flood the list.
        """
        items = [r for r in self.list_recent() if r.get("request") != request]
        if request.get("live") and items and items[0].get("request", {}).get("live"):
            items.pop(0)
        items.insert(0, {"request": request, "ts": time.time()})
        self.set(self.RECENT_KEY, items[: self.RECENT_MAX])

    def clear_recent(self) -> None:
        self.set(self.RECENT_KEY, [])

    # ---------------------------------------------------------------- graphics
    @staticmethod
    def _graphic(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "name": row["name"],
            "data": json.loads(row["data"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_graphics(self, kind: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM graphics WHERE kind=? ORDER BY name COLLATE NOCASE", (kind,)).fetchall()
        return [self._graphic(r) for r in rows]

    def get_graphic(self, kind: str, gid: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM graphics WHERE kind=? AND id=?", (kind, gid)).fetchone()
        return self._graphic(row) if row else None

    def find_graphic(self, kind: str, ref) -> dict | None:
        """By id (int or digits) or by name (case-insensitive)."""
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            g = self.get_graphic(kind, int(ref))
            if g:
                return g
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM graphics WHERE kind=? AND name=? COLLATE NOCASE", (kind, str(ref))
            ).fetchone()
        return self._graphic(row) if row else None

    def create_graphic(self, kind: str, name: str, data: dict) -> dict:
        now = time.time()
        try:
            with self._lock:
                cur = self._db.execute(
                    "INSERT INTO graphics(kind, name, data, created_at, updated_at) VALUES(?,?,?,?,?)",
                    (kind, name, json.dumps(data), now, now),
                )
                self._db.commit()
        except sqlite3.IntegrityError as exc:
            raise DuplicateName(f"a {kind} named {name!r} already exists") from exc
        return self.get_graphic(kind, cur.lastrowid)  # type: ignore[return-value]

    def update_graphic(self, kind: str, gid: int, name: str, data: dict) -> dict | None:
        try:
            with self._lock:
                cur = self._db.execute(
                    "UPDATE graphics SET name=?, data=?, updated_at=? WHERE kind=? AND id=?",
                    (name, json.dumps(data), time.time(), kind, gid),
                )
                self._db.commit()
        except sqlite3.IntegrityError as exc:
            raise DuplicateName(f"a {kind} named {name!r} already exists") from exc
        return self.get_graphic(kind, gid) if cur.rowcount else None

    def delete_graphic(self, kind: str, gid: int) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM graphics WHERE kind=? AND id=?", (kind, gid))
            self._db.commit()
        return cur.rowcount > 0

    def upsert_graphic(self, kind: str, name: str, data: dict) -> dict:
        existing = self.find_graphic(kind, name) if not name.isdigit() else None
        if existing:
            return self.update_graphic(kind, existing["id"], existing["name"], data)  # type: ignore[return-value]
        return self.create_graphic(kind, name, data)

    # ---------------------------------------------------------------- schedules
    @staticmethod
    def _schedule(row: sqlite3.Row) -> dict:
        return {**json.loads(row["data"]), "id": row["id"], "created_at": row["created_at"],
                "updated_at": row["updated_at"]}

    def list_schedules(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM schedules ORDER BY id").fetchall()
        return [self._schedule(r) for r in rows]

    def get_schedule(self, sid: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
        return self._schedule(row) if row else None

    def create_schedule(self, data: dict) -> dict:
        now = time.time()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO schedules(data, created_at, updated_at) VALUES(?,?,?)", (json.dumps(data), now, now)
            )
            self._db.commit()
        return self.get_schedule(cur.lastrowid)  # type: ignore[return-value]

    def update_schedule(self, sid: int, data: dict, touch: bool = True) -> dict | None:
        """touch=False: bookkeeping (last_run) only, keeps updated_at."""
        with self._lock:
            if touch:
                cur = self._db.execute("UPDATE schedules SET data=?, updated_at=? WHERE id=?",
                                       (json.dumps(data), time.time(), sid))
            else:
                cur = self._db.execute("UPDATE schedules SET data=? WHERE id=?", (json.dumps(data), sid))
            self._db.commit()
        return self.get_schedule(sid) if cur.rowcount else None

    def delete_schedule(self, sid: int) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM schedules WHERE id=?", (sid,))
            self._db.commit()
        return cur.rowcount > 0

    # ---------------------------------------------------------------- kv
    def get(self, key: str):
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def set(self, key: str, value) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )
            self._db.commit()
