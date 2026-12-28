from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api/robot", tags=["robot"])


@router.get("/debug")
async def debug(request: Request) -> dict:
    has_mqtt = hasattr(request.app.state, "mqtt")
    mqtt = getattr(request.app.state, "mqtt", None)
    mqtt_type = type(mqtt).__name__ if mqtt else "None"
    return {"has_mqtt": has_mqtt, "mqtt_type": mqtt_type, "version": "0.1.1"}


class CommandRequest(BaseModel):
    command: str  # start, stop, pause, resume, dock


class CleanRequest(BaseModel):
    region_ids: list[str]


@router.get("")
async def get_status(request: Request) -> dict:
    mqtt = getattr(request.app.state, "mqtt", None)
    if mqtt is None:
        return {"status": "not_configured", "connected": False, "battery": 0, "phase": "unknown"}
    try:
        state_dict = mqtt.state.to_dict()
    except Exception:
        state_dict = {"status": "unknown", "battery": 0, "phase": "unknown"}
    return {
        **state_dict,
        "connected": mqtt.connected,
    }


@router.post("/command")
async def send_command(request: Request, body: CommandRequest) -> dict:
    mqtt = request.app.state.mqtt
    if not mqtt.connected:
        raise HTTPException(503, "Robot not connected")
    mqtt.send_command(body.command, None)
    return {"ok": True, "command": body.command}


@router.post("/clean")
async def clean_rooms(request: Request, body: CleanRequest) -> dict:
    mqtt = request.app.state.mqtt
    db = request.app.state.db
    if not mqtt.connected:
        raise HTTPException(503, "Robot not connected")

    robot = await db.get_first_robot()
    if not robot:
        raise HTTPException(400, "No robot configured")

    maps = await db.list_maps()
    if not maps:
        raise HTTPException(400, "No maps imported")

    current_map = maps[0]
    regions = [{"region_id": rid, "type": "rid"} for rid in body.region_ids]

    mqtt.send_command("cleanRoom", {
        "pmap_id": current_map["pmap_id"],
        "user_pmapv_id": current_map.get("user_pmapv_id", ""),
        "regions": regions,
    })
    return {"ok": True, "rooms": body.region_ids}


@router.get("/stream")
async def state_stream(request: Request) -> StreamingResponse:
    mqtt = request.app.state.mqtt

    async def event_generator() -> AsyncGenerator[str, None]:
        last_state = ""
        while True:
            current = json.dumps(mqtt.state.to_dict(), sort_keys=True)
            if current != last_state:
                last_state = current
                yield f"data: {current}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
