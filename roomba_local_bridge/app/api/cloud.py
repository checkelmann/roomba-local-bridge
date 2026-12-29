from __future__ import annotations

import asyncio
import logging
import os

import aiohttp
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

from app.mqtt_client import RoombaMQTT

router = APIRouter(prefix="/api/cloud", tags=["cloud"])
logger = logging.getLogger(__name__)

SUPERVISOR_API = "http://supervisor/core/api"


def _connect_mqtt(app, robot_ip: str) -> None:
    """Connect (or reconnect) MQTT and HA bridge after import."""
    import asyncio

    async def _do_connect():
        db = app.state.db
        ha_bridge = app.state.ha_bridge

        robot = await db.get_first_robot()
        if not robot:
            logger.warning("No robot in DB after import, cannot connect MQTT")
            return

        # Disconnect old MQTT if any
        old_mqtt = getattr(app.state, 'mqtt', None)
        if old_mqtt and hasattr(old_mqtt, 'disconnect') and callable(old_mqtt.disconnect):
            try:
                old_mqtt.disconnect()
            except Exception:
                pass

        try:
            def on_state_change(state, changed):
                ha_bridge.publish_state(state.to_dict())

            mqtt = RoombaMQTT(
                ip=robot["ip"],
                blid=robot["blid"],
                password=robot["mqtt_password"],
                port=8883,
                on_state_change=on_state_change,
            )
            mqtt.connect()
            app.state.mqtt = mqtt
            logger.info("MQTT reconnected to robot at %s after import", robot["ip"])

            # Start HA bridge
            all_rooms = await db.list_rooms()
            first_map = await db.list_maps()
            map_data = first_map[0] if first_map else None

            def on_ha_command(command, params):
                logger.info("HA command: %s params=%s", command, params)
                mqtt.send_command(command, params)

            await ha_bridge.start(robot, all_rooms, map_data, on_command=on_ha_command)

            # Publish map image
            if map_data:
                full_map = await db.get_map(map_data["pmap_id"])
                if full_map and full_map.get("bitmap"):
                    ha_bridge.publish_map_image(full_map["bitmap"])

        except Exception as e:
            logger.error("MQTT connect after import failed: %s", e)

    asyncio.create_task(_do_connect())


class ImportRequest(BaseModel):
    email: str
    password: str
    robot_ip: str = "192.168.0.8"


@router.post("/import")
async def trigger_import(request: Request, body: ImportRequest) -> dict:
    scraper = request.app.state.scraper
    if scraper.status == "running":
        raise HTTPException(409, "Import already running")

    async def _import_and_connect():
        await scraper.import_from_cloud(body.email, body.password, body.robot_ip)
        # After successful import, connect MQTT to the robot
        _connect_mqtt(request.app, body.robot_ip)

    asyncio.create_task(_import_and_connect())
    return {"ok": True, "status": "running"}


@router.get("/status")
async def import_status(request: Request) -> dict:
    scraper = request.app.state.scraper
    return {
        "status": scraper.status,
        "error": scraper.error_message,
    }


@router.post("/import-from-ha")
async def import_from_ha(request: Request) -> dict:
    """Import room data from Roomba+ HA integration entities."""
    db = request.app.state.db
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    if not token:
        raise HTTPException(500, "No SUPERVISOR_TOKEN — is this running as an HA add-on?")

    headers = {"Authorization": f"Bearer {token}"}

    async with aiohttp.ClientSession() as session:
        # Find the Roomba+ zone select entity that has room data
        zone_entity = await _find_zone_select_entity(session, headers)
        if not zone_entity:
            raise HTTPException(404, "No Roomba+ zone select entity found in HA")

        attrs = zone_entity.get("attributes", {})
        pmap_id = attrs.get("pmap_id", "")
        map_name = attrs.get("map_name", "Main Map")
        segment_type = attrs.get("segment_type", {})
        region_icons = attrs.get("region_icons", {})
        zone_room = attrs.get("zone_room", {})
        region_areas = attrs.get("region_areas_m2", {})

        if not pmap_id:
            raise HTTPException(404, "No pmap_id found in Roomba+ entity")

        # Get robot info from our DB (should exist from cloud import)
        robot = await db.get_first_robot()
        blid = robot["blid"] if robot else ""

        # Save map
        await db.upsert_map(
            pmap_id=pmap_id,
            robot_blid=blid,
            user_pmapv_id="",
            bitmap=None,
            metadata=None,
        )

        # Build room list from segment_type (rooms only, not zones)
        rooms_saved = 0
        region_id_counter = 0
        for name, seg_type in segment_type.items():
            if seg_type == "room":
                await db.upsert_room(
                    region_id=str(region_id_counter),
                    map_id=pmap_id,
                    name=name,
                    room_type="rid",
                    polygon=[],
                )
                rooms_saved += 1
                region_id_counter += 1

        # Also save zones
        zones_saved = 0
        for name, seg_type in segment_type.items():
            if seg_type == "zone":
                await db.upsert_room(
                    region_id=f"z{region_id_counter}",
                    map_id=pmap_id,
                    name=name,
                    room_type="zid",
                    polygon=[],
                )
                zones_saved += 1
                region_id_counter += 1

        # Import favorites from vacuum entity
        favs_saved = 0
        vacuum_state = await _find_vacuum_entity(session, headers)
        if vacuum_state:
            favorites = vacuum_state.get("attributes", {}).get("favorites", [])
            for fav in favorites:
                fav_name = fav.get("name", "")
                if fav_name:
                    await db.create_favorite(fav_name, [])
                    favs_saved += 1

        logger.info(
            "HA import complete: map=%s, %d rooms, %d zones, %d favorites",
            pmap_id, rooms_saved, zones_saved, favs_saved,
        )

        return {
            "ok": True,
            "pmap_id": pmap_id,
            "map_name": map_name,
            "rooms": rooms_saved,
            "zones": zones_saved,
            "favorites": favs_saved,
        }


async def _find_zone_select_entity(session: aiohttp.ClientSession, headers: dict) -> dict | None:
    """Find the Roomba+ cloud zone select entity via HA API."""
    url = f"{SUPERVISOR_API}/states"
    try:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                logger.warning("Failed to fetch HA states: HTTP %d", resp.status)
                return None
            states = await resp.json()
            for state in states:
                eid = state.get("entity_id", "")
                if eid.startswith("select.") and "cloud_zone" in eid:
                    attrs = state.get("attributes", {})
                    if "pmap_id" in attrs and "segment_type" in attrs:
                        logger.info("Found Roomba+ zone entity: %s", eid)
                        return state
    except Exception as e:
        logger.warning("HA API query failed: %s", e)
    return None


async def _find_vacuum_entity(session: aiohttp.ClientSession, headers: dict) -> dict | None:
    """Find the Roomba+ vacuum entity via HA API."""
    url = f"{SUPERVISOR_API}/states"
    try:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                return None
            states = await resp.json()
            for state in states:
                eid = state.get("entity_id", "")
                if eid.startswith("vacuum.") and "robby" in eid.lower():
                    return state
            # Fallback: any vacuum with roomba-style attributes
            for state in states:
                eid = state.get("entity_id", "")
                if eid.startswith("vacuum."):
                    attrs = state.get("attributes", {})
                    if "favorites" in attrs:
                        return state
    except Exception as e:
        logger.warning("HA API vacuum query failed: %s", e)
    return None
