"""Publish HA MQTT Discovery messages so the robot appears as native HA entities."""
from __future__ import annotations

import json
import logging
import os
import time

import aiohttp
import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)

SUPERVISOR_API = "http://supervisor"
DISCOVERY_PREFIX = "homeassistant"
TOPIC_PREFIX = "roomba_bridge"


class HAMqttBridge:
    """Bridges robot state to HA via MQTT Discovery."""

    def __init__(self) -> None:
        self._client: mqtt.Client | None = None
        self._connected = False
        self._robot_blid = ""
        self._robot_name = ""
        self._pmap_id = ""
        self._user_pmapv_id = ""
        self._rooms: list[dict] = []
        self._on_command = None  # callback(command, params)

    async def start(self, robot_data: dict, rooms: list[dict], map_data: dict | None,
                    on_command=None) -> None:
        """Connect to HA MQTT broker and publish discovery."""
        self._robot_blid = robot_data.get("blid", "")
        self._robot_name = robot_data.get("name", "Roomba")
        self._rooms = rooms
        self._on_command = on_command

        if map_data:
            self._pmap_id = map_data.get("pmap_id", "")
            self._user_pmapv_id = map_data.get("user_pmapv_id", "")

        # Get MQTT broker details: env vars > Supervisor API > defaults
        host = os.environ.get("MQTT_HOST", "")
        port_str = os.environ.get("MQTT_PORT", "")
        username = os.environ.get("MQTT_USERNAME", "")
        password = os.environ.get("MQTT_PASSWORD", "")

        if host and username:
            logger.info("Using MQTT credentials from environment")
            port = int(port_str) if port_str else 1883
        else:
            logger.info("No MQTT env vars, trying Supervisor API")
            broker = await self._get_mqtt_config()
            if broker:
                host = broker.get("host", "core-mosquitto")
                port = broker.get("port", 1883)
                username = broker.get("username", "")
                password = broker.get("password", "")
            if not host or not username:
                logger.warning("Supervisor API did not return MQTT creds, using HA defaults")
                host = host or "core-mosquitto"
                port = port if isinstance(port, int) else 1883

        logger.info("Connecting to HA MQTT broker at %s:%d", host, port)

        self._client = mqtt.Client(
            client_id=f"roomba_bridge_{self._robot_blid[:8]}",
            protocol=mqtt.MQTTv311,
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        )
        if username:
            self._client.username_pw_set(username, password)
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message

        logger.info("HA MQTT: connecting with user=%s host=%s port=%d", username, host, port)
        try:
            self._client.connect(host, port, keepalive=60)
            self._client.loop_start()
        except Exception as e:
            logger.error("Failed to connect to HA MQTT: %s", e)

    async def _get_mqtt_config(self) -> dict | None:
        """Get MQTT broker details from Supervisor services API."""
        token = os.environ.get("SUPERVISOR_TOKEN", "")
        if not token:
            logger.warning("No SUPERVISOR_TOKEN, trying default MQTT config")
            return {"host": "core-mosquitto", "port": 1883}

        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"{SUPERVISOR_API}/services/mqtt", headers=headers
                ) as resp:
                    if resp.status != 200:
                        logger.warning("Supervisor MQTT service query failed: %d", resp.status)
                        return {"host": "core-mosquitto", "port": 1883}
                    data = await resp.json()
                    mqtt_data = data.get("data", {})
                    logger.info("MQTT service config: host=%s port=%s",
                                mqtt_data.get("host"), mqtt_data.get("port"))
                    return mqtt_data
        except Exception as e:
            logger.warning("Failed to get MQTT config: %s", e)
            return {"host": "core-mosquitto", "port": 1883}

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        # paho v2 uses ReasonCode objects
        rc_val = rc.value if hasattr(rc, 'value') else rc
        if rc_val != 0:
            logger.error("HA MQTT connect failed: %s (rc=%s)", rc, rc_val)
            return

        self._connected = True
        logger.info("Connected to HA MQTT broker")

        # Subscribe to command topics
        uid = self._unique_id
        client.subscribe(f"{TOPIC_PREFIX}/{uid}/vacuum/set", qos=1)
        client.subscribe(f"{TOPIC_PREFIX}/{uid}/vacuum/clean_segment", qos=1)

        # Publish discovery configs
        self._publish_discovery()

    def _on_message(self, client, userdata, msg):
        """Handle commands from HA."""
        topic = msg.topic
        payload = msg.payload.decode()
        logger.info("HA MQTT command: topic=%s payload=%s", topic, payload)

        uid = self._unique_id
        if topic == f"{TOPIC_PREFIX}/{uid}/vacuum/set":
            self._handle_vacuum_command(payload)
        elif topic == f"{TOPIC_PREFIX}/{uid}/vacuum/clean_segment":
            self._handle_clean_segment(payload)

    def _handle_vacuum_command(self, payload: str):
        if self._on_command:
            cmd_map = {
                "start": "start",
                "stop": "stop",
                "pause": "pause",
                "return_to_base": "dock",
            }
            cmd = cmd_map.get(payload, payload)
            self._on_command(cmd, None)

    def _handle_clean_segment(self, payload: str):
        """Handle clean specific rooms command."""
        if not self._on_command:
            return
        try:
            data = json.loads(payload)
            segments = data if isinstance(data, list) else [data]
            regions = []
            for seg in segments:
                rid = str(seg) if not isinstance(seg, dict) else seg.get("region_id", "")
                regions.append({
                    "region_id": rid,
                    "type": "rid",
                })
            params = {
                "pmap_id": self._pmap_id,
                "user_pmapv_id": self._user_pmapv_id,
                "regions": regions,
            }
            self._on_command("cleanRoom", params)
        except Exception as e:
            logger.warning("Failed to parse clean_segment: %s", e)

    @property
    def _unique_id(self) -> str:
        return self._robot_blid.lower()[:16] if self._robot_blid else "roomba"

    @property
    def _device_info(self) -> dict:
        return {
            "identifiers": [f"roomba_bridge_{self._robot_blid}"],
            "name": self._robot_name,
            "manufacturer": "iRobot",
            "model": "Roomba Combo j7+",
        }

    def _publish_discovery(self):
        """Publish MQTT discovery configs for all entities."""
        uid = self._unique_id

        # Vacuum entity — HA auto-detects features from configured topics
        obj_id = self._robot_name.lower().replace(" ", "_")
        self._publish_config(f"{DISCOVERY_PREFIX}/vacuum/{uid}/config", {
            "name": None,
            "unique_id": f"{uid}_vacuum",
            "object_id": f"{obj_id}_local",
            "device": self._device_info,
            "state_topic": f"{TOPIC_PREFIX}/{uid}/vacuum/state",
            "state_value_template": "{{ value_json.state }}",
            "command_topic": f"{TOPIC_PREFIX}/{uid}/vacuum/set",
            "json_attributes_topic": f"{TOPIC_PREFIX}/{uid}/vacuum/attributes",
            "fan_speed_list": ["eco", "normal", "boost"],
            "set_fan_speed_topic": f"{TOPIC_PREFIX}/{uid}/vacuum/set_fan_speed",
            "send_command_topic": f"{TOPIC_PREFIX}/{uid}/vacuum/send_command",
            "availability_topic": f"{TOPIC_PREFIX}/{uid}/availability",
            "payload_available": "online",
            "payload_not_available": "offline",
        })

        # Battery sensor
        self._publish_config(f"{DISCOVERY_PREFIX}/sensor/{uid}_battery/config", {
            "name": "Batterie",
            "unique_id": f"{uid}_battery",
            "object_id": f"{self._robot_name.lower().replace(' ', '_')}_battery",
            "device": self._device_info,
            "device_class": "battery",
            "unit_of_measurement": "%",
            "state_topic": f"{TOPIC_PREFIX}/{uid}/battery/state",
            "availability_topic": f"{TOPIC_PREFIX}/{uid}/availability",
        })

        # Status sensor
        self._publish_config(f"{DISCOVERY_PREFIX}/sensor/{uid}_status/config", {
            "name": "Status",
            "unique_id": f"{uid}_status",
            "object_id": f"{self._robot_name.lower().replace(' ', '_')}_status",
            "device": self._device_info,
            "icon": "mdi:robot-vacuum",
            "state_topic": f"{TOPIC_PREFIX}/{uid}/status/state",
            "availability_topic": f"{TOPIC_PREFIX}/{uid}/availability",
        })

        # Phase sensor
        self._publish_config(f"{DISCOVERY_PREFIX}/sensor/{uid}_phase/config", {
            "name": "Phase",
            "unique_id": f"{uid}_phase",
            "object_id": f"{self._robot_name.lower().replace(' ', '_')}_phase",
            "device": self._device_info,
            "icon": "mdi:information-outline",
            "state_topic": f"{TOPIC_PREFIX}/{uid}/phase/state",
            "availability_topic": f"{TOPIC_PREFIX}/{uid}/availability",
        })

        # Bin full binary sensor
        self._publish_config(f"{DISCOVERY_PREFIX}/binary_sensor/{uid}_bin/config", {
            "name": "Behälter voll",
            "unique_id": f"{uid}_bin_full",
            "object_id": f"{self._robot_name.lower().replace(' ', '_')}_bin_full",
            "device": self._device_info,
            "device_class": "problem",
            "state_topic": f"{TOPIC_PREFIX}/{uid}/bin_full/state",
            "payload_on": "ON",
            "payload_off": "OFF",
            "availability_topic": f"{TOPIC_PREFIX}/{uid}/availability",
        })

        # Camera entity for map
        self._publish_config(f"{DISCOVERY_PREFIX}/camera/{uid}_map/config", {
            "name": "Karte",
            "unique_id": f"{uid}_map",
            "object_id": f"{self._robot_name.lower().replace(' ', '_')}_map",
            "device": self._device_info,
            "topic": f"{TOPIC_PREFIX}/{uid}/map/image",
            "image_encoding": "b64",
            "availability_topic": f"{TOPIC_PREFIX}/{uid}/availability",
        })

        # Publish availability
        self._client.publish(
            f"{TOPIC_PREFIX}/{uid}/availability", "online", retain=True
        )

        # Publish initial state so entity doesn't show "unknown"
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/vacuum/state",
                             json.dumps({"state": "docked", "battery_level": 0}), retain=True)
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/battery/state", "0", retain=True)
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/status/state", "idle", retain=True)
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/phase/state", "idle", retain=True)
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/bin_full/state", "OFF", retain=True)

        logger.info("Published MQTT discovery for %s (%s)", self._robot_name, uid)

    def _publish_config(self, topic: str, payload: dict):
        """Publish a discovery config message with retain."""
        self._client.publish(topic, json.dumps(payload), retain=True, qos=1)

    def publish_state(self, state: dict):
        """Publish robot state to HA via MQTT."""
        if not self._client or not self._connected:
            return

        uid = self._unique_id

        # Vacuum state
        status = state.get("status", "unknown")
        # Map to HA vacuum states
        ha_state_map = {
            "cleaning": "cleaning",
            "returning": "returning",
            "charging": "docked",
            "recharging": "docked",
            "stopped": "idle",
            "stuck": "error",
            "emptying_bin": "cleaning",
            "unknown": "idle",
        }
        ha_state = ha_state_map.get(status, "idle")
        battery = state.get("battery", 0)
        vacuum_payload = json.dumps({"state": ha_state, "battery_level": battery})
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/vacuum/state", vacuum_payload, retain=True)

        # Vacuum attributes (rooms, pmap_id etc.)
        attrs = {
            "_mqtt_uid": uid,
            "rooms": {r["name"]: r["region_id"] for r in self._rooms},
            "pmap_id": self._pmap_id,
            "user_pmapv_id": self._user_pmapv_id,
            "phase": state.get("phase", ""),
            "mission_id": state.get("mission_id", ""),
            "error": state.get("error", 0),
            "position": state.get("position", {}),
        }
        self._client.publish(
            f"{TOPIC_PREFIX}/{uid}/vacuum/attributes",
            json.dumps(attrs), retain=True,
        )

        # Battery
        battery = state.get("battery", 0)
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/battery/state", str(battery), retain=True)

        # Status
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/status/state", status, retain=True)

        # Phase
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/phase/state",
                             state.get("phase", "unknown"), retain=True)

        # Bin full
        bin_full = "ON" if state.get("bin_full", False) else "OFF"
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/bin_full/state", bin_full, retain=True)

    def publish_map_image(self, image_bytes: bytes):
        """Publish map image to MQTT for the camera entity."""
        if not self._client or not self._connected:
            return
        import base64
        uid = self._unique_id
        b64 = base64.b64encode(image_bytes).decode()
        self._client.publish(f"{TOPIC_PREFIX}/{uid}/map/image", b64, retain=True)
        logger.info("Published map image to MQTT (%d bytes)", len(image_bytes))

    def stop(self):
        if self._client:
            uid = self._unique_id
            self._client.publish(
                f"{TOPIC_PREFIX}/{uid}/availability", "offline", retain=True
            )
            self._client.loop_stop()
            self._client.disconnect()
            self._connected = False
