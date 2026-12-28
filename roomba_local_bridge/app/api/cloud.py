from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/cloud", tags=["cloud"])


class ImportRequest(BaseModel):
    email: str
    password: str
    robot_ip: str = "192.168.0.8"


@router.post("/import")
async def trigger_import(request: Request, body: ImportRequest) -> dict:
    scraper = request.app.state.scraper
    if scraper.status == "running":
        raise HTTPException(409, "Import already running")

    asyncio.create_task(scraper.import_from_cloud(body.email, body.password, body.robot_ip))
    return {"ok": True, "status": "running"}


@router.get("/status")
async def import_status(request: Request) -> dict:
    scraper = request.app.state.scraper
    return {
        "status": scraper.status,
        "error": scraper.error_message,
    }
