from __future__ import annotations

import json
import uuid

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS robots (
    blid TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    model TEXT,
    ip TEXT NOT NULL,
    mqtt_password TEXT NOT NULL,
    firmware TEXT,
    capabilities TEXT
);

CREATE TABLE IF NOT EXISTS maps (
    pmap_id TEXT PRIMARY KEY,
    robot_blid TEXT REFERENCES robots(blid),
    user_pmapv_id TEXT,
    bitmap BLOB,
    metadata TEXT,
    imported_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS rooms (
    region_id TEXT PRIMARY KEY,
    map_id TEXT REFERENCES maps(pmap_id),
    name TEXT NOT NULL,
    type TEXT DEFAULT 'rid',
    polygon TEXT NOT NULL,
    color TEXT,
    modified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS favorites (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    region_ids TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS missions (
    id TEXT PRIMARY KEY,
    robot_blid TEXT REFERENCES robots(blid),
    started_at TIMESTAMP,
    ended_at TIMESTAMP,
    rooms TEXT,
    area_sqft REAL,
    duration_min INTEGER,
    result TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


class Database:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    async def fetch_all(self, query: str, params: tuple = ()) -> list[dict]:
        assert self._conn
        cursor = await self._conn.execute(query, params)
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def fetch_one(self, query: str, params: tuple = ()) -> dict | None:
        assert self._conn
        cursor = await self._conn.execute(query, params)
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def upsert_robot(self, blid: str, name: str, model: str, ip: str, mqtt_password: str, firmware: str = "") -> None:
        assert self._conn
        await self._conn.execute(
            """INSERT INTO robots (blid, name, model, ip, mqtt_password, firmware)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(blid) DO UPDATE SET name=?, model=?, ip=?, mqtt_password=?, firmware=?""",
            (blid, name, model, ip, mqtt_password, firmware, name, model, ip, mqtt_password, firmware),
        )
        await self._conn.commit()

    async def get_robot(self, blid: str) -> dict | None:
        return await self.fetch_one("SELECT * FROM robots WHERE blid = ?", (blid,))

    async def get_first_robot(self) -> dict | None:
        return await self.fetch_one("SELECT * FROM robots LIMIT 1")

    async def upsert_map(self, pmap_id: str, robot_blid: str, user_pmapv_id: str = "", bitmap: bytes | None = None, metadata: dict | None = None) -> None:
        assert self._conn
        await self._conn.execute(
            """INSERT INTO maps (pmap_id, robot_blid, user_pmapv_id, bitmap, metadata)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(pmap_id) DO UPDATE SET
                 user_pmapv_id=?, bitmap=COALESCE(?, bitmap), metadata=COALESCE(?, metadata),
                 imported_at=CURRENT_TIMESTAMP""",
            (pmap_id, robot_blid, user_pmapv_id, bitmap, json.dumps(metadata) if metadata else None,
             user_pmapv_id, bitmap, json.dumps(metadata) if metadata else None),
        )
        await self._conn.commit()

    async def get_map(self, pmap_id: str) -> dict | None:
        return await self.fetch_one("SELECT * FROM maps WHERE pmap_id = ?", (pmap_id,))

    async def list_maps(self) -> list[dict]:
        return await self.fetch_all("SELECT pmap_id, robot_blid, user_pmapv_id, imported_at FROM maps")

    async def upsert_room(self, region_id: str, map_id: str, name: str, room_type: str = "rid", polygon: list | None = None, color: str | None = None) -> None:
        assert self._conn
        await self._conn.execute(
            """INSERT INTO rooms (region_id, map_id, name, type, polygon, color)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(region_id) DO UPDATE SET
                 name=?, type=?, polygon=COALESCE(?, polygon), color=COALESCE(?, color),
                 modified_at=CURRENT_TIMESTAMP""",
            (region_id, map_id, name, room_type, json.dumps(polygon) if polygon else "[]", color,
             name, room_type, json.dumps(polygon) if polygon else None, color),
        )
        await self._conn.commit()

    async def list_rooms(self, map_id: str | None = None) -> list[dict]:
        if map_id:
            return await self.fetch_all("SELECT * FROM rooms WHERE map_id = ?", (map_id,))
        return await self.fetch_all("SELECT * FROM rooms")

    async def get_room(self, region_id: str) -> dict | None:
        return await self.fetch_one("SELECT * FROM rooms WHERE region_id = ?", (region_id,))

    async def update_room(self, region_id: str, **fields) -> None:
        assert self._conn
        sets, vals = [], []
        for key, val in fields.items():
            if key == "polygon":
                val = json.dumps(val)
            sets.append(f"{key} = ?")
            vals.append(val)
        sets.append("modified_at = CURRENT_TIMESTAMP")
        vals.append(region_id)
        await self._conn.execute(f"UPDATE rooms SET {', '.join(sets)} WHERE region_id = ?", tuple(vals))
        await self._conn.commit()

    async def delete_room(self, region_id: str) -> None:
        assert self._conn
        await self._conn.execute("DELETE FROM rooms WHERE region_id = ?", (region_id,))
        await self._conn.commit()

    async def create_favorite(self, name: str, region_ids: list[str]) -> str:
        assert self._conn
        fav_id = uuid.uuid4().hex[:12]
        await self._conn.execute(
            "INSERT INTO favorites (id, name, region_ids) VALUES (?, ?, ?)",
            (fav_id, name, json.dumps(region_ids)),
        )
        await self._conn.commit()
        return fav_id

    async def list_favorites(self) -> list[dict]:
        return await self.fetch_all("SELECT * FROM favorites")

    async def get_favorite(self, fav_id: str) -> dict | None:
        return await self.fetch_one("SELECT * FROM favorites WHERE id = ?", (fav_id,))

    async def update_favorite(self, fav_id: str, name: str | None = None, region_ids: list[str] | None = None) -> None:
        assert self._conn
        sets, vals = [], []
        if name is not None:
            sets.append("name = ?")
            vals.append(name)
        if region_ids is not None:
            sets.append("region_ids = ?")
            vals.append(json.dumps(region_ids))
        if sets:
            vals.append(fav_id)
            await self._conn.execute(f"UPDATE favorites SET {', '.join(sets)} WHERE id = ?", tuple(vals))
            await self._conn.commit()

    async def delete_favorite(self, fav_id: str) -> None:
        assert self._conn
        await self._conn.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
        await self._conn.commit()

    async def add_mission(self, mission_id: str, robot_blid: str, started_at: str, rooms: list[str] | None = None) -> None:
        assert self._conn
        await self._conn.execute(
            "INSERT OR IGNORE INTO missions (id, robot_blid, started_at, rooms) VALUES (?, ?, ?, ?)",
            (mission_id, robot_blid, started_at, json.dumps(rooms) if rooms else None),
        )
        await self._conn.commit()

    async def update_mission(self, mission_id: str, **fields) -> None:
        assert self._conn
        sets, vals = [], []
        for key, val in fields.items():
            if key == "rooms":
                val = json.dumps(val)
            sets.append(f"{key} = ?")
            vals.append(val)
        vals.append(mission_id)
        await self._conn.execute(f"UPDATE missions SET {', '.join(sets)} WHERE id = ?", tuple(vals))
        await self._conn.commit()

    async def list_missions(self, limit: int = 50) -> list[dict]:
        return await self.fetch_all("SELECT * FROM missions ORDER BY started_at DESC LIMIT ?", (limit,))

    async def set_setting(self, key: str, value: str) -> None:
        assert self._conn
        await self._conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=?",
            (key, value, value),
        )
        await self._conn.commit()

    async def get_setting(self, key: str) -> str | None:
        row = await self.fetch_one("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else None
