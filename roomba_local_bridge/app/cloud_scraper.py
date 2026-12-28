from __future__ import annotations

import logging
from dataclasses import dataclass, field

import aiohttp

from app.db import Database

logger = logging.getLogger(__name__)

DISCOVERY_URL = "https://disc-prod.iot.irobotapi.com/v1/discover/endpoints?country_code=US"
GIGYA_LOGIN_URL = "https://accounts.us1.gigya.com/accounts.login"
GIGYA_JWT_URL = "https://accounts.us1.gigya.com/accounts.getJWT"
IROBOT_ROBOTS_URL = "https://disc-prod.iot.irobotapi.com/v2/robot"


@dataclass
class CloudImportResult:
    robot_blid: str = ""
    robot_name: str = ""
    robot_model: str = ""
    robot_ip: str = ""
    mqtt_password: str = ""
    firmware: str = ""
    maps: list[dict] = field(default_factory=list)
    favorites: list[dict] = field(default_factory=list)


class CloudScraper:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.status = "idle"
        self.error_message: str | None = None

    async def import_from_cloud(self, email: str, password: str, robot_ip: str) -> CloudImportResult:
        self.status = "running"
        self.error_message = None

        try:
            async with aiohttp.ClientSession() as session:
                logger.info("Discovering API key...")
                api_key = await self._discover_api_key(session)

                logger.info("Authenticating with Gigya...")
                gigya_token = await self._gigya_login(session, email, password, api_key)

                logger.info("Getting JWT...")
                jwt = await self._gigya_get_jwt(session, gigya_token, api_key)

                logger.info("Fetching robots...")
                robots = await self._get_robots(session, jwt)

                if not robots:
                    raise ValueError("No robots found in iRobot account")

                robot_data = robots[0]
                blid = robot_data.get("blid", "")
                mqtt_password = robot_data.get("password", "")

                logger.info("Fetching maps and rooms...")
                maps_data = await self._get_maps(session, jwt, blid)

                logger.info("Fetching favorites...")
                favorites_data = await self._get_favorites(session, jwt, blid)

                result = CloudImportResult(
                    robot_blid=blid,
                    robot_name=robot_data.get("name", "Roomba"),
                    robot_model=robot_data.get("sku", ""),
                    robot_ip=robot_ip,
                    mqtt_password=mqtt_password,
                    firmware=robot_data.get("softwareVer", ""),
                    maps=maps_data,
                    favorites=favorites_data,
                )

                await self.save_to_db(result)
                self.status = "done"
                return result

        except Exception as e:
            logger.error("Cloud import failed: %s", e)
            self.status = "error"
            self.error_message = str(e)
            raise

    async def save_to_db(self, result: CloudImportResult) -> None:
        await self.db.upsert_robot(
            blid=result.robot_blid,
            name=result.robot_name,
            model=result.robot_model,
            ip=result.robot_ip,
            mqtt_password=result.mqtt_password,
            firmware=result.firmware,
        )

        for map_data in result.maps:
            await self.db.upsert_map(
                pmap_id=map_data["pmap_id"],
                robot_blid=result.robot_blid,
                user_pmapv_id=map_data.get("user_pmapv_id", ""),
                bitmap=map_data.get("bitmap"),
                metadata=map_data.get("metadata"),
            )
            for room in map_data.get("rooms", []):
                await self.db.upsert_room(
                    region_id=room["region_id"],
                    map_id=map_data["pmap_id"],
                    name=room["name"],
                    room_type=room.get("type", "rid"),
                    polygon=room.get("polygon", []),
                )

        for fav in result.favorites:
            await self.db.create_favorite(fav["name"], fav["region_ids"])

    async def _discover_api_key(self, session: aiohttp.ClientSession) -> str:
        async with session.get(DISCOVERY_URL) as resp:
            data = await resp.json(content_type=None)
            try:
                return data["gigya"]["api_key"]
            except (KeyError, TypeError):
                raise ValueError(f"Could not find Gigya API key in discovery response: {data}")

    async def _gigya_login(self, session: aiohttp.ClientSession, email: str, password: str, api_key: str) -> str:
        async with session.post(GIGYA_LOGIN_URL, data={
            "apiKey": api_key,
            "loginID": email,
            "password": password,
            "targetEnv": "mobile",
        }) as resp:
            data = await resp.json(content_type=None)
            if data.get("errorCode", 0) != 0:
                raise ValueError(f"Gigya login failed: {data.get('errorMessage', 'unknown')}")
            logger.info("Gigya login response keys: %s", list(data.keys()))
            session_info = data.get("sessionInfo", {})
            logger.info("Gigya sessionInfo keys: %s", list(session_info.keys()))
            return session_info["sessionToken"]

    async def _gigya_get_jwt(self, session: aiohttp.ClientSession, session_token: str, api_key: str) -> str:
        async with session.post(GIGYA_JWT_URL, data={
            "apiKey": api_key,
            "oauth_token": session_token,
            "fields": "data.uid",
            "targetEnv": "mobile",
        }) as resp:
            data = await resp.json(content_type=None)
            if data.get("errorCode", 0) != 0:
                raise ValueError(f"Gigya JWT failed: {data.get('errorMessage', 'unknown')}")
            logger.info("Gigya JWT response keys: %s", list(data.keys()))
            if "id_token" in data:
                return data["id_token"]
            raise ValueError(f"No id_token in Gigya JWT response. Keys: {list(data.keys())}")

    async def _get_robots(self, session: aiohttp.ClientSession, jwt: str) -> list[dict]:
        headers = {"Authorization": f"Bearer {jwt}"}
        async with session.get(IROBOT_ROBOTS_URL, headers=headers) as resp:
            data = await resp.json(content_type=None)
            return data if isinstance(data, list) else data.get("robots", [])

    async def _get_maps(self, session: aiohttp.ClientSession, jwt: str, blid: str) -> list[dict]:
        headers = {"Authorization": f"Bearer {jwt}"}
        url = f"{IROBOT_ROBOTS_URL}/{blid}/missions/pmaps"
        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    logger.warning("Could not fetch maps: HTTP %d", resp.status)
                    return []
                data = await resp.json(content_type=None)
                return data if isinstance(data, list) else [data]
        except Exception as e:
            logger.warning("Maps fetch failed: %s", e)
            return []

    async def _get_favorites(self, session: aiohttp.ClientSession, jwt: str, blid: str) -> list[dict]:
        headers = {"Authorization": f"Bearer {jwt}"}
        url = f"{IROBOT_ROBOTS_URL}/{blid}/favorites"
        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    logger.warning("Could not fetch favorites: HTTP %d", resp.status)
                    return []
                data = await resp.json(content_type=None)
                return data if isinstance(data, list) else []
        except Exception as e:
            logger.warning("Favorites fetch failed: %s", e)
            return []
