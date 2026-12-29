from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse, urlencode, quote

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
    http_base_auth: str


@dataclass
class _GigyaCredentials:
    uid: str
    uid_signature: str
    signature_timestamp: str


@dataclass
class _AwsCredentials:
    access_key_id: str
    secret_key: str
    session_token: str
    region: str


def _sigv4_headers(
    creds: _AwsCredentials,
    method: str,
    url: str,
    query_params: dict[str, str] | None = None,
    body: str = "",
) -> dict[str, str]:
    """Generate AWS SigV4 signed headers for a request."""
    parsed = urlparse(url)
    host = parsed.netloc
    path = parsed.path or "/"

    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    # Canonical query string
    if query_params:
        canonical_qs = "&".join(
            f"{quote(k, safe='')}={quote(v, safe='')}"
            for k, v in sorted(query_params.items())
        )
    else:
        canonical_qs = ""

    payload_hash = hashlib.sha256(body.encode()).hexdigest()

    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-date:{amz_date}\n"
        f"x-amz-security-token:{creds.session_token}\n"
    )
    signed_headers = "host;x-amz-date;x-amz-security-token"

    canonical_request = (
        f"{method}\n{path}\n{canonical_qs}\n"
        f"{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )

    service = "execute-api"
    scope = f"{date_stamp}/{creds.region}/{service}/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n"
        + hashlib.sha256(canonical_request.encode()).hexdigest()
    )

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    signing_key = _sign(
        _sign(
            _sign(
                _sign(f"AWS4{creds.secret_key}".encode(), date_stamp),
                creds.region,
            ),
            service,
        ),
        "aws4_request",
    )

    signature = hmac.new(signing_key, string_to_sign.encode(), hashlib.sha256).hexdigest()

    return {
        "Host": host,
        "X-Amz-Date": amz_date,
        "X-Amz-Security-Token": creds.session_token,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={creds.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }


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

                logger.info("Robot found: blid=%s name=%s sku=%s", blid, robot_data.get("name", "?"), robot_data.get("sku", "?"))

                # Extract AWS credentials for authenticated API calls
                cred_data = login_data.get("credentials", {})
                aws_creds = _AwsCredentials(
                    access_key_id=cred_data.get("AccessKeyId", ""),
                    secret_key=cred_data.get("SecretKey", ""),
                    session_token=cred_data.get("SessionToken", ""),
                    region=cred_data.get("CognitoId", "us-east-1").split(":")[0],
                )

                logger.info("AWS credentials obtained, region=%s", aws_creds.region)

                # Fetch maps using SigV4-authenticated requests
                maps_data = await self._get_maps(session, aws_creds, blid, discovery)
                favorites_data = await self._get_favorites(session, aws_creds, blid, discovery)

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
            gigya = data.get("gigya", {})
            current = data.get("current_deployment", "")
            deployments = data.get("deployments", {})
            deployment = deployments.get(current, {})
            http_base = deployment.get("httpBase", "https://unauth1.prod.iot.irobotapi.com")
            http_base_auth = deployment.get("httpBaseAuth", "")
            if not http_base_auth:
                http_base_auth = http_base
            logger.info("Discovery: httpBase=%s httpBaseAuth=%s", http_base, http_base_auth)
            return _DiscoveryInfo(
                api_key=gigya.get("api_key", ""),
                datacenter_domain=gigya.get("datacenter_domain", "us1.gigya.com"),
                http_base=http_base,
                http_base_auth=http_base_auth,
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

    async def _sigv4_get(
        self, session: aiohttp.ClientSession, aws_creds: _AwsCredentials, url: str,
        query_params: dict[str, str] | None = None,
    ) -> aiohttp.ClientResponse:
        """Make a SigV4-authenticated GET request."""
        headers = _sigv4_headers(aws_creds, "GET", url, query_params)
        full_url = url
        if query_params:
            full_url = f"{url}?{urlencode(query_params)}"
        return await session.get(full_url, headers=headers)

    async def _get_maps(
        self, session: aiohttp.ClientSession, aws_creds: _AwsCredentials, blid: str, discovery: _DiscoveryInfo
    ) -> list[dict]:
        base = discovery.http_base_auth.rstrip("/")
        url = f"{base}/v1/p2maps"
        query = {"robotId": blid, "visible": "true"}
        try:
            async with await self._sigv4_get(session, aws_creds, url, query) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    logger.warning("Could not fetch maps: HTTP %d — %s", resp.status, body[:500])
                    return []
                data = await resp.json(content_type=None)
                logger.info("Maps response: %d entries", len(data) if isinstance(data, list) else 1)

                maps_list = data if isinstance(data, list) else [data]
                result = []
                for m in maps_list:
                    p2map_id = m.get("p2map_id", "")
                    active_vid = m.get("active_p2mapv_id", "")

                    # Fetch map version to get room names
                    rooms = []
                    if p2map_id and active_vid:
                        rooms = await self._get_map_rooms(session, aws_creds, p2map_id, active_vid, discovery)

                    result.append({
                        "pmap_id": p2map_id,
                        "user_pmapv_id": active_vid,
                        "name": m.get("name", ""),
                        "rooms": rooms,
                    })
                return result
        except Exception as e:
            logger.warning("Maps fetch failed: %s", e)
            return []

    async def _get_map_rooms(
        self, session: aiohttp.ClientSession, aws_creds: _AwsCredentials,
        p2map_id: str, version_id: str, discovery: _DiscoveryInfo,
    ) -> list[dict]:
        """Fetch map version document to get region/room names."""
        base = discovery.http_base_auth.rstrip("/")
        url = f"{base}/v1/p2maps/{p2map_id}/versions/{version_id}"
        try:
            async with await self._sigv4_get(session, aws_creds, url) as resp:
                if resp.status != 200:
                    logger.warning("Could not fetch map version: HTTP %d", resp.status)
                    return []
                data = await resp.json(content_type=None)

                # Rooms are in geojson_details.regions
                regions = []
                geojson = data.get("geojson_details", {})
                for region in geojson.get("regions", []):
                    regions.append({
                        "region_id": region.get("id", ""),
                        "name": region.get("name", f"Room {region.get('id', '?')}"),
                        "type": region.get("region_type", "rid"),
                    })

                logger.info("Map %s has %d regions", p2map_id, len(regions))
                return regions
        except Exception as e:
            logger.warning("Map version fetch failed: %s", e)
            return []

    async def _get_favorites(
        self, session: aiohttp.ClientSession, aws_creds: _AwsCredentials, blid: str, discovery: _DiscoveryInfo
    ) -> list[dict]:
        base = discovery.http_base_auth.rstrip("/")
        url = f"{base}/v1/user/favorites"
        query = {"app_edition": "1"}
        try:
            async with await self._sigv4_get(session, aws_creds, url, query) as resp:
                if resp.status != 200:
                    logger.warning("Could not fetch favorites: HTTP %d", resp.status)
                    return []
                data = await resp.json(content_type=None)
                if not isinstance(data, list):
                    return []

                result = []
                for fav in data:
                    name = fav.get("name", "")
                    # Extract region IDs from the favorite's command
                    region_ids = []
                    command = fav.get("command", {})
                    if isinstance(command, str):
                        import json
                        try:
                            command = json.loads(command)
                        except (json.JSONDecodeError, TypeError):
                            command = {}
                    for region in command.get("regions", []):
                        rid = region.get("region_id", "")
                        if rid:
                            region_ids.append(rid)
                    if name:
                        result.append({"name": name, "region_ids": region_ids})
                return result
        except Exception as e:
            logger.warning("Favorites fetch failed: %s", e)
            return []
