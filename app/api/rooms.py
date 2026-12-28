from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


class RoomUpdate(BaseModel):
    name: str | None = None
    polygon: list[list[float]] | None = None
    color: str | None = None


class MergeRequest(BaseModel):
    region_ids: list[str]
    new_name: str


class SplitRequest(BaseModel):
    room_id: str
    split_line: list[list[float]]


@router.get("")
async def list_rooms(request: Request, map_id: str | None = None) -> list[dict]:
    db = request.app.state.db
    rooms = await db.list_rooms(map_id)
    result = []
    for r in rooms:
        room = dict(r)
        if isinstance(room.get("polygon"), str):
            room["polygon"] = json.loads(room["polygon"])
        result.append(room)
    return result


@router.put("/{region_id}")
async def update_room(request: Request, region_id: str, body: RoomUpdate) -> dict:
    db = request.app.state.db
    room = await db.get_room(region_id)
    if not room:
        raise HTTPException(404, "Room not found")
    updates = body.model_dump(exclude_none=True)
    if updates:
        await db.update_room(region_id, **updates)
    return {"ok": True, "region_id": region_id}


@router.post("/merge")
async def merge_rooms(request: Request, body: MergeRequest) -> dict:
    db = request.app.state.db
    if len(body.region_ids) < 2:
        raise HTTPException(400, "Need at least 2 rooms to merge")

    rooms = []
    for rid in body.region_ids:
        room = await db.get_room(rid)
        if not room:
            raise HTTPException(404, f"Room {rid} not found")
        rooms.append(room)

    all_points = []
    for r in rooms:
        poly = json.loads(r["polygon"]) if isinstance(r["polygon"], str) else r["polygon"]
        all_points.extend(poly)

    xs = [p[0] for p in all_points]
    ys = [p[1] for p in all_points]
    merged_polygon = [
        [min(xs), min(ys)],
        [max(xs), min(ys)],
        [max(xs), max(ys)],
        [min(xs), max(ys)],
    ]

    primary_id = body.region_ids[0]
    await db.update_room(primary_id, name=body.new_name, polygon=merged_polygon)
    for rid in body.region_ids[1:]:
        await db.delete_room(rid)

    return {"ok": True, "region_id": primary_id, "name": body.new_name}


@router.post("/split")
async def split_room(request: Request, body: SplitRequest) -> dict:
    db = request.app.state.db
    room = await db.get_room(body.room_id)
    if not room:
        raise HTTPException(404, "Room not found")

    poly = json.loads(room["polygon"]) if isinstance(room["polygon"], str) else room["polygon"]

    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    split_x = (body.split_line[0][0] + body.split_line[1][0]) / 2

    poly_a = [[min(xs), min(ys)], [split_x, min(ys)], [split_x, max(ys)], [min(xs), max(ys)]]
    poly_b = [[split_x, min(ys)], [max(xs), min(ys)], [max(xs), max(ys)], [split_x, max(ys)]]

    new_id = uuid.uuid4().hex[:12]
    await db.update_room(body.room_id, polygon=poly_a)
    await db.upsert_room(new_id, room["map_id"], room["name"] + " (2)", room["type"], poly_b)

    return {"ok": True, "rooms": [body.room_id, new_id]}
