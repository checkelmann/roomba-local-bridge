from __future__ import annotations

import json

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/missions", tags=["missions"])


@router.get("")
async def list_missions(request: Request, limit: int = 50) -> list[dict]:
    db = request.app.state.db
    missions = await db.list_missions(limit)
    result = []
    for m in missions:
        mission = dict(m)
        if isinstance(mission.get("rooms"), str):
            mission["rooms"] = json.loads(mission["rooms"])
        result.append(mission)
    return result
