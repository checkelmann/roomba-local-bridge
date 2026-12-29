from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings
from app.db import Database
from app.cloud_scraper import CloudScraper
from app.mqtt_client import RoombaMQTT, RobotState
from app.api import robot, maps, rooms, favorites, missions, cloud

import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(name)s: %(message)s")
logger = logging.getLogger(__name__)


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

        # Try to connect MQTT if robot credentials exist in DB
        mqtt = None
        robot_data = await db.get_first_robot()
        if robot_data:
            try:
                mqtt = RoombaMQTT(
                    ip=robot_data["ip"],
                    blid=robot_data["blid"],
                    password=robot_data["mqtt_password"],
                    port=settings.mqtt_port,
                )
                mqtt.connect()
                logger.info("MQTT client connected to %s", robot_data["ip"])
            except Exception as e:
                logger.warning("Could not connect MQTT: %s", e)
                mqtt = None

        if mqtt is None:
            # Create a dummy MQTT-like object so API doesn't crash
            class DummyMQTT:
                connected = False
                state = RobotState()
                def send_command(self, *a, **kw): pass
            mqtt = DummyMQTT()

        app.state.mqtt = mqtt

        yield

        if hasattr(mqtt, 'disconnect') and callable(mqtt.disconnect):
            try:
                mqtt.disconnect()
            except Exception:
                pass
        await db.close()

    app = FastAPI(title="Roomba Local Bridge", lifespan=lifespan, redirect_slashes=False)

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
