from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse, urlencode, quote

import asyncio
import json
import ssl
import threading

import aiohttp
import paho.mqtt.client as paho_mqtt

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

                # Step 1: Get pmap info from robot via MQTT shadow state
                pmap_info = await self._get_pmap_from_robot(robot_ip, blid, mqtt_password)

                # Step 2: Fetch maps using per-robot endpoint with known pmap IDs
                maps_data = await self._get_maps(session, aws_creds, blid, discovery, pmap_info)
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

    async def _get_pmap_from_robot(self, ip: str, blid: str, password: str) -> list[dict]:
        """Connect to robot via MQTT and read pmap IDs from shadow state."""
        logger.info("Connecting to robot MQTT to get pmap info...")
        result: list[dict] = []
        got_data = threading.Event()

        def on_connect(client, userdata, flags, rc, properties=None):
            if rc == 0:
                logger.info("MQTT connected to robot for pmap extraction")
                client.subscribe(f"$aws/things/{blid}/shadow/update")
                client.subscribe(f"$aws/things/{blid}/shadow/get/accepted")
                client.publish(f"$aws/things/{blid}/shadow/get", "", qos=0)
            else:
                logger.error("MQTT connect failed rc=%d", rc)
                got_data.set()

        def on_message(client, userdata, msg):
            try:
                payload = json.loads(msg.payload.decode())
                reported = payload.get("state", {}).get("reported", {})
                if not reported:
                    return

                # Extract pmaps: [{pmap_id: version_id}, ...]
                pmaps = reported.get("pmaps", [])
                if pmaps:
                    for pmap_entry in pmaps:
                        for pmap_id, version_id in pmap_entry.items():
                            result.append({"pmap_id": pmap_id, "version_id": version_id})
                    logger.info("Got %d pmaps from robot: %s", len(result), result)

                # Also try cleanSchedule2 for user_pmapv_id
                cs2 = reported.get("cleanSchedule2", [])
                if cs2:
                    for sched in cs2:
                        pid = sched.get("pmap_id", "")
                        vid = sched.get("user_pmapv_id", "")
                        if pid and vid:
                            existing = [r for r in result if r["pmap_id"] == pid]
                            if existing:
                                existing[0]["user_pmapv_id"] = vid
                            else:
                                result.append({"pmap_id": pid, "version_id": vid})
                            logger.info("cleanSchedule2: pmap_id=%s user_pmapv_id=%s", pid, vid)

                if result:
                    got_data.set()
            except Exception as e:
                logger.warning("MQTT pmap parse error: %s", e)

        client = paho_mqtt.Client(
            client_id=blid,
            protocol=paho_mqtt.MQTTv311,
            callback_api_version=paho_mqtt.CallbackAPIVersion.VERSION2,
        )
        client.username_pw_set(blid, password)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        client.tls_set_context(ctx)
        client.on_connect = on_connect
        client.on_message = on_message

        try:
            client.connect(ip, 8883, keepalive=30)
            client.loop_start()
            # Wait up to 15 seconds for pmap data (threading.Event supports timeout)
            await asyncio.get_event_loop().run_in_executor(None, lambda: got_data.wait(15))
        except Exception as e:
            logger.warning("Error getting pmap from robot: %s", e)
        finally:
            client.loop_stop()
            client.disconnect()

        logger.info("Pmap extraction result: %s", result)
        return result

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
        self, session: aiohttp.ClientSession, aws_creds: _AwsCredentials, blid: str,
        discovery: _DiscoveryInfo, pmap_info: list[dict] | None = None,
    ) -> list[dict]:
        base = discovery.http_base_auth.rstrip("/")
        result = []

        # Strategy 1: Use pmap IDs from robot MQTT state (most reliable)
        if pmap_info:
            for pinfo in pmap_info:
                pmap_id = pinfo["pmap_id"]
                version_ids = [pinfo["version_id"]]
                if "user_pmapv_id" in pinfo and pinfo["user_pmapv_id"] != pinfo["version_id"]:
                    version_ids.append(pinfo["user_pmapv_id"])

                rooms = []
                umf_data = None
                used_version = ""
                for vid in version_ids:
                    rooms, umf_data = await self._get_map_rooms(session, aws_creds, blid, pmap_id, vid, discovery)
                    if rooms:
                        used_version = vid
                        break

                # Generate bitmap from UMF polygon data
                bitmap = None
                if umf_data:
                    bitmap = self._render_map_from_umf(umf_data, rooms)

                result.append({
                    "pmap_id": pmap_id,
                    "user_pmapv_id": used_version or version_ids[0],
                    "name": "",
                    "rooms": rooms,
                    "bitmap": bitmap,
                })

            if any(m["rooms"] for m in result):
                return result

        # Strategy 2: List maps via per-robot endpoint /v1/{blid}/pmaps
        logger.info("Trying per-robot pmaps endpoint...")
        url = f"{base}/v1/{blid}/pmaps"
        try:
            async with await self._sigv4_get(session, aws_creds, url) as resp:
                body = await resp.text()
                logger.info("GET /v1/{blid}/pmaps → HTTP %d, body=%s", resp.status, body[:1000])
                if resp.status == 200:
                    data = json.loads(body)
                    maps_list = data if isinstance(data, list) else [data]
                    for m in maps_list:
                        p2map_id = m.get("p2map_id", m.get("pmap_id", ""))
                        active_vid = m.get("active_p2mapv_id", m.get("active_pmapv_id", ""))
                        if p2map_id and active_vid:
                            rooms, umf_data = await self._get_map_rooms(session, aws_creds, blid, p2map_id, active_vid, discovery)
                            bitmap = self._render_map_from_umf(umf_data, rooms) if umf_data else None
                            result.append({
                                "pmap_id": p2map_id,
                                "user_pmapv_id": active_vid,
                                "name": m.get("name", ""),
                                "rooms": rooms,
                                "bitmap": bitmap,
                            })
                    if result:
                        return result
        except Exception as e:
            logger.warning("Per-robot pmaps failed: %s", e)

        # Strategy 3: Fall back to old generic endpoint
        logger.info("Trying generic p2maps endpoint...")
        url = f"{base}/v1/p2maps"
        query = {"robotId": blid, "visible": "true"}
        try:
            async with await self._sigv4_get(session, aws_creds, url, query) as resp:
                body = await resp.text()
                logger.info("GET /v1/p2maps → HTTP %d, body=%s", resp.status, body[:1000])
                if resp.status == 200:
                    data = json.loads(body)
                    maps_list = data if isinstance(data, list) else [data]
                    for m in maps_list:
                        p2map_id = m.get("p2map_id", "")
                        active_vid = m.get("active_p2mapv_id", "")
                        if p2map_id and active_vid:
                            rooms, umf_data = await self._get_map_rooms(session, aws_creds, blid, p2map_id, active_vid, discovery)
                            bitmap = self._render_map_from_umf(umf_data, rooms) if umf_data else None
                            result.append({
                                "pmap_id": p2map_id,
                                "user_pmapv_id": active_vid,
                                "name": m.get("name", ""),
                                "rooms": rooms,
                                "bitmap": bitmap,
                            })
        except Exception as e:
            logger.warning("Generic p2maps failed: %s", e)

        return result

    async def _get_map_rooms(
        self, session: aiohttp.ClientSession, aws_creds: _AwsCredentials,
        blid: str, pmap_id: str, version_id: str, discovery: _DiscoveryInfo,
    ) -> tuple[list[dict], dict | None]:
        """Fetch map version document to get region/room names. Returns (regions, umf_data)."""
        base = discovery.http_base_auth.rstrip("/")

        # Try per-robot versioned endpoint first (most likely to work)
        endpoints = [
            f"{base}/v1/{blid}/pmaps/{pmap_id}/versions/{version_id}/umf",
            f"{base}/v1/{blid}/pmaps/{pmap_id}/versions/{version_id}",
            f"{base}/v1/p2maps/{pmap_id}/versions/{version_id}",
        ]

        for url in endpoints:
            try:
                async with await self._sigv4_get(session, aws_creds, url) as resp:
                    body = await resp.text()
                    logger.info("GET %s → HTTP %d, body=%s",
                                url.replace(base, ""), resp.status, body[:500])
                    if resp.status != 200:
                        continue
                    data = json.loads(body)

                    regions = self._extract_regions(data)
                    if regions:
                        logger.info("Found %d regions from %s", len(regions), url.replace(base, ""))
                        return regions, data
            except Exception as e:
                logger.warning("Endpoint %s failed: %s", url.replace(base, ""), e)

        return [], None

    @staticmethod
    def _extract_regions(data: dict) -> list[dict]:
        """Extract region/room info from various response formats."""
        regions = []

        # Format 1: geojson_details.regions (standard p2maps response)
        geojson = data.get("geojson_details", {})
        for region in geojson.get("regions", []):
            regions.append({
                "region_id": str(region.get("id", "")),
                "name": region.get("name", f"Room {region.get('id', '?')}"),
                "type": region.get("region_type", "rid"),
            })
        if regions:
            return regions

        # Format 2: UMF format - regions nested inside maps[].regions[]
        for map_obj in data.get("maps", []):
            # Build point lookup — UMF uses points2d (array of {id, x, y})
            points = {}
            # Try multiple possible keys for the points array
            points_src = (map_obj.get("points2d")
                          or map_obj.get("points")
                          or data.get("points2d")
                          or data.get("points")
                          or [])
            logger.info("UMF map keys: %s, points2d count: %d", list(map_obj.keys()), len(points_src))
            if points_src:
                sample = points_src[:3]
                logger.info("points2d sample: %s", sample)
                logger.info("points2d resolved: %d entries, sample keys: %s",
                            len(points), list(points.keys())[:5] if points else [])
            for pt in points_src:
                if isinstance(pt, dict):
                    pid = str(pt.get("id", ""))
                    # UMF uses "coordinates": [x, y] format
                    coords = pt.get("coordinates")
                    if coords and isinstance(coords, (list, tuple)) and len(coords) >= 2:
                        points[pid] = (coords[0], coords[1])
                    else:
                        points[pid] = (pt.get("x", 0), pt.get("y", 0))
                elif isinstance(pt, (list, tuple)) and len(pt) >= 3:
                    # [id, x, y] format
                    points[str(pt[0])] = (pt[1], pt[2])

            for region in map_obj.get("regions", []):
                rid = str(region.get("id", ""))
                name = region.get("name", f"Room {rid}")
                rtype = region.get("type", region.get("region_type", "rid"))

                # Resolve polygon from geometry.ids → actual coordinates
                polygon = []
                geom = region.get("geometry", {})
                if geom.get("type") == "polygon" and "ids" in geom:
                    # ids is a list of rings, each ring is a list of point IDs
                    for ring in geom["ids"]:
                        for pid in ring:
                            pt = points.get(str(pid))
                            if pt:
                                polygon.append(list(pt))
                    if not polygon:
                        logger.warning("Region %s: %d point IDs but 0 resolved. Sample IDs: %s, available keys sample: %s",
                                       rid, sum(len(r) for r in geom["ids"]),
                                       str(geom["ids"][0][:3]) if geom["ids"] else "[]",
                                       str(list(points.keys())[:5]))

                regions.append({
                    "region_id": rid,
                    "name": name,
                    "type": rtype,
                    "polygon": polygon,
                })
        if regions:
            return regions

        # Format 3: Flat regions at top level
        for region in data.get("regions", []):
            regions.append({
                "region_id": str(region.get("id", region.get("region_id", ""))),
                "name": region.get("name", f"Room {region.get('id', '?')}"),
                "type": region.get("region_type", region.get("type", "rid")),
            })

        return regions

    @staticmethod
    def _render_map_from_umf(umf_data: dict, rooms: list[dict]) -> bytes | None:
        """Render a PNG map image from UMF polygon data. Also updates room polygons to pixel coords."""
        try:
            import io
            from PIL import Image, ImageDraw

            # Collect all polygon points to determine bounds
            all_points = []
            for room in rooms:
                for pt in room.get("polygon", []):
                    all_points.append(pt)

            if not all_points:
                logger.warning("No polygon data to render map")
                return None

            xs = [p[0] for p in all_points]
            ys = [p[1] for p in all_points]
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)

            # Add padding
            pad_frac = 0.05
            raw_w = max_x - min_x
            raw_h = max_y - min_y
            pad = max(raw_w, raw_h) * pad_frac + 1
            width = raw_w + 2 * pad
            height = raw_h + 2 * pad

            # Scale to reasonable image size (target ~800px on longest side)
            target = 800
            scale = target / max(width, height, 1)
            img_w = max(int(width * scale), 100)
            img_h = max(int(height * scale), 100)

            img = Image.new('RGBA', (img_w, img_h), (13, 13, 26, 255))
            draw = ImageDraw.Draw(img)

            palette = [
                (233, 69, 96), (15, 142, 168), (76, 175, 80), (255, 152, 0),
                (156, 39, 176), (0, 188, 212), (205, 220, 57), (255, 87, 34),
                (96, 125, 139), (121, 85, 72),
            ]

            for i, room in enumerate(rooms):
                poly = room.get("polygon", [])
                if len(poly) < 3:
                    continue

                # Transform coordinates to pixel space
                img_poly = []
                pixel_poly = []
                for pt in poly:
                    px = (pt[0] - min_x + pad) * scale
                    py = (pt[1] - min_y + pad) * scale
                    img_poly.append((int(px), int(py)))
                    pixel_poly.append([round(px, 1), round(py, 1)])

                # Update room polygon to pixel coordinates for frontend rendering
                room["polygon"] = pixel_poly

                color = palette[i % len(palette)]
                fill = color + (80,)  # semi-transparent
                outline = color + (200,)
                draw.polygon(img_poly, fill=fill, outline=outline)

            buf = io.BytesIO()
            img.save(buf, format='PNG')
            logger.info("Generated map image: %dx%d, %d bytes, scale=%.1f",
                        img_w, img_h, buf.tell(), scale)
            return buf.getvalue()
        except ImportError:
            logger.warning("Pillow not installed, cannot render map image")
            return None
        except Exception as e:
            logger.warning("Map rendering failed: %s", e)
            return None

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
