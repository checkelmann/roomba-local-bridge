from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

import aiohttp

from app.db import Database

logger = logging.getLogger(__name__)

DISCOVERY_URL = "https://disc-prod.iot.irobotapi.com/v1/discover/endpoints?country_code=US"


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


@dataclass
class _DiscoveryInfo:
    api_key: str
    datacenter_domain: str
    http_base: str


@dataclass
class _GigyaCredentials:
    uid: str
    uid_signature: str
    signature_timestamp: str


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
                logger.info("Discovering endpoints...")
                discovery = await self._discover(session)

                logger.info("Authenticating with Gigya...")
                gigya_creds = await self._gigya_login(session, email, password, discovery)

                logger.info("Logging into iRobot cloud...")
                login_data = await self._irobot_login(session, gigya_creds, discovery)

                robots = login_data.get("robots", {})
                if not robots:
                    raise ValueError("No robots found in iRobot account")

                # robots is a dict keyed by blid
                blid = next(iter(robots))
                robot_data = robots[blid]
                mqtt_password = robot_data.get("password", "")

                logger.info("Robot found: blid=%s name=%s", blid, robot_data.get("name", "?"))

                # Get maps and favorites using the token from login
                token = login_data.get("token", "")
                maps_data = await self._get_maps(session, token, blid, discovery)
                favorites_data = await self._get_favorites(session, token, blid, discovery)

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

    async def _discover(self, session: aiohttp.ClientSession) -> _DiscoveryInfo:
        async with session.get(DISCOVERY_URL) as resp:
            data = await resp.json(content_type=None)
            logger.info("Discovery response keys: %s", list(data.keys()))
            gigya = data.get("gigya", {})
            current = data.get("current_deployment", "")
            deployments = data.get("deployments", {})
            deployment = deployments.get(current, {})
            http_base = deployment.get("httpBase", "")
            if not http_base:
                # fallback to httpBaseAuth
                http_base = deployment.get("httpBaseAuth", "https://unauth1.prod.iot.irobotapi.com")
            return _DiscoveryInfo(
                api_key=gigya.get("api_key", ""),
                datacenter_domain=gigya.get("datacenter_domain", "us1.gigya.com"),
                http_base=http_base,
            )

    async def _gigya_login(
        self, session: aiohttp.ClientSession, email: str, password: str, discovery: _DiscoveryInfo
    ) -> _GigyaCredentials:
        url = f"https://accounts.{discovery.datacenter_domain}/accounts.login"
        async with session.post(url, data={
            "loginMode": "standard",
            "loginID": email,
            "password": password,
            "include": "profile,data,emails,subscriptions,preferences,",
            "includeUserInfo": "true",
            "targetEnv": "mobile",
            "source": "showScreenSet",
            "sdk": "ios_swift_1.3.0",
            "sessionExpiration": "-2",
            "apikey": discovery.api_key,
        }) as resp:
            data = await resp.json(content_type=None)
            error_code = data.get("errorCode", 0)
            if error_code != 0:
                msg = data.get("errorMessage", "unknown")
                if error_code == 403041 or "temporarily locked" in msg.lower():
                    raise ValueError(f"Account temporarily locked: {msg}")
                raise ValueError(f"Gigya login failed: {msg}")
            return _GigyaCredentials(
                uid=data["UID"],
                uid_signature=data["UIDSignature"],
                signature_timestamp=str(data["signatureTimestamp"]),
            )

    async def _irobot_login(
        self, session: aiohttp.ClientSession, creds: _GigyaCredentials, discovery: _DiscoveryInfo
    ) -> dict:
        url = f"{discovery.http_base}/v2/login"
        payload = {
            "app_id": "ANDROID-C7FB240E-DF34-42D7-AE4E-A8C17079A294",
            "assume_robot_ownership": "0",
            "gigya": {
                "signature": creds.uid_signature,
                "timestamp": creds.signature_timestamp,
                "uid": creds.uid,
            },
        }
        async with session.post(url, json=payload) as resp:
            data = await resp.json(content_type=None)
            logger.info("iRobot login response keys: %s", list(data.keys()))
            if "robots" not in data:
                raise ValueError(f"iRobot login failed: {data}")
            return data

    async def _get_maps(
        self, session: aiohttp.ClientSession, token: str, blid: str, discovery: _DiscoveryInfo
    ) -> list[dict]:
        # Try authenticated endpoint first, fall back to discovery-based URL
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        url = f"{discovery.http_base}/v2/robot/{blid}/missions/pmaps"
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

    async def _get_favorites(
        self, session: aiohttp.ClientSession, token: str, blid: str, discovery: _DiscoveryInfo
    ) -> list[dict]:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        url = f"{discovery.http_base}/v2/robot/{blid}/favorites"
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
