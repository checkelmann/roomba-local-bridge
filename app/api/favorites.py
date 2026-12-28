from __future__ import annotations

import json

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/favorites", tags=["favorites"])


class FavoriteCreate(BaseModel):
    name: str
    region_ids: list[str]


class FavoriteUpdate(BaseModel):
    name: str | None = None
    region_ids: list[str] | None = None


@router.get("")
async def list_favorites(request: Request) -> list[dict]:
    db = request.app.state.db
    favs = await db.list_favorites()
    result = []
    for f in favs:
        fav = dict(f)
        if isinstance(fav.get("region_ids"), str):
            fav["region_ids"] = json.loads(fav["region_ids"])
        result.append(fav)
    return result


@router.post("")
async def create_favorite(request: Request, body: FavoriteCreate) -> dict:
    db = request.app.state.db
    fav_id = await db.create_favorite(body.name, body.region_ids)
    return {"ok": True, "id": fav_id}


@router.put("/{fav_id}")
async def update_favorite(request: Request, fav_id: str, body: FavoriteUpdate) -> dict:
    db = request.app.state.db
    fav = await db.get_favorite(fav_id)
    if not fav:
        raise HTTPException(404, "Favorite not found")
    await db.update_favorite(fav_id, name=body.name, region_ids=body.region_ids)
    return {"ok": True, "id": fav_id}


@router.delete("/{fav_id}")
async def delete_favorite(request: Request, fav_id: str) -> dict:
    db = request.app.state.db
    await db.delete_favorite(fav_id)
    return {"ok": True}
