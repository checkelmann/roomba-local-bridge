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
from app.ha_mqtt import HAMqttBridge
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

        # HA MQTT bridge for entity discovery
        ha_bridge = HAMqttBridge()
        app.state.ha_bridge = ha_bridge

        # Try to connect MQTT if robot credentials exist in DB
        mqtt = None
        robot_data = await db.get_first_robot()
        if robot_data:
            try:
                def on_state_change(state: RobotState, changed: list[str]):
                    ha_bridge.publish_state(state.to_dict())

                mqtt = RoombaMQTT(
                    ip=robot_data["ip"],
                    blid=robot_data["blid"],
                    password=robot_data["mqtt_password"],
                    port=settings.mqtt_port,
                    on_state_change=on_state_change,
                )
                mqtt.connect()
                logger.info("MQTT client connected to %s", robot_data["ip"])

                # Start HA MQTT bridge
                all_rooms = await db.list_rooms()
                first_map = await db.list_maps()
                map_data = first_map[0] if first_map else None

                def on_ha_command(command, params):
                    logger.info("HA command: %s params=%s", command, params)
                    mqtt.send_command(command, params)

                await ha_bridge.start(robot_data, all_rooms, map_data, on_command=on_ha_command)

                # Publish map image if available
                if map_data:
                    full_map = await db.get_map(map_data["pmap_id"])
                    if full_map and full_map.get("bitmap"):
                        ha_bridge.publish_map_image(full_map["bitmap"])

            except Exception as e:
                logger.warning("Could not connect MQTT: %s", e)
                mqtt = None

        if mqtt is None:
            class DummyMQTT:
                connected = False
                state = RobotState()
                def send_command(self, *a, **kw): pass
            mqtt = DummyMQTT()

        app.state.mqtt = mqtt

        yield

        ha_bridge.stop()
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
