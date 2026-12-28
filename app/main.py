from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings
from app.db import Database
from app.cloud_scraper import CloudScraper
from app.api import robot, maps, rooms, favorites, missions, cloud


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        settings = Settings.load()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path)
        await db.init()
        app.state.db = db
        app.state.settings = settings
        app.state.scraper = CloudScraper(db)
        yield
        await db.close()

    app = FastAPI(title="Roomba Local Bridge", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(robot.router)
    app.include_router(maps.router)
    app.include_router(rooms.router)
    app.include_router(favorites.router)
    app.include_router(missions.router)
    app.include_router(cloud.router)

    static_dir = Path(__file__).parent / "static"
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

    return app


if __name__ == "__main__":
    import uvicorn
    app = create_app()
    uvicorn.run(app, host="0.0.0.0", port=8099)
