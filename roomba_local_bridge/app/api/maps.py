from __future__ import annotations

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import Response

router = APIRouter(prefix="/api/maps", tags=["maps"])


@router.get("")
async def list_maps(request: Request) -> list[dict]:
    db = request.app.state.db
    return await db.list_maps()


@router.get("/{pmap_id}")
async def get_map(request: Request, pmap_id: str) -> dict:
    db = request.app.state.db
    m = await db.get_map(pmap_id)
    if not m:
        raise HTTPException(404, "Map not found")
    rooms = await db.list_rooms(pmap_id)
    return {
        "pmap_id": m["pmap_id"],
        "robot_blid": m["robot_blid"],
        "user_pmapv_id": m["user_pmapv_id"],
        "metadata": m["metadata"],
        "imported_at": m["imported_at"],
        "rooms": rooms,
    }


@router.get("/{pmap_id}/image")
async def get_map_image(request: Request, pmap_id: str) -> Response:
    db = request.app.state.db
    m = await db.get_map(pmap_id)
    if not m or not m["bitmap"]:
        raise HTTPException(404, "Map image not found")
    return Response(content=m["bitmap"], media_type="image/png")
