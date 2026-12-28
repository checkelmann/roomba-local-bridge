from __future__ import annotations

import json
import logging
import ssl
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


@dataclass
class RobotState:
    status: str = "unknown"
    phase: str = "unknown"
    battery: int = 0
    bin_present: bool = True
    bin_full: bool = False
    position: dict = field(default_factory=dict)
    mission_id: str | None = None
    error: int = 0
    software_version: str = ""
    name: str = ""

    def apply_delta(self, delta: dict) -> list[str]:
        """Apply a state delta from the robot. Returns list of changed field names."""
        changed = []
        reported = delta.get("state", {}).get("reported", {})
        if not reported:
            return changed

        if "batPct" in reported:
            self.battery = reported["batPct"]
            changed.append("battery")

        if "bin" in reported:
            self.bin_present = reported["bin"].get("present", self.bin_present)
            self.bin_full = reported["bin"].get("full", self.bin_full)
            changed.extend(["bin_present", "bin_full"])

        if "cleanMissionStatus" in reported:
            cms = reported["cleanMissionStatus"]
            self.phase = cms.get("phase", self.phase)
            self.error = cms.get("error", self.error)
            self.mission_id = cms.get("mssnM", self.mission_id)
            changed.extend(["phase", "mission_id", "error"])
            phase_to_status = {
                "run": "cleaning",
                "hmUsrDock": "returning",
                "hmMidMsn": "recharging",
                "hmPostMsn": "returning",
                "charge": "charging",
                "stop": "stopped",
                "stuck": "stuck",
                "evac": "emptying_bin",
            }
            self.status = phase_to_status.get(self.phase, self.phase)
            changed.append("status")

        if "pose" in reported:
            point = reported["pose"].get("point", {})
            self.position = {
                "x": point.get("x", 0),
                "y": point.get("y", 0),
                "theta": reported["pose"].get("theta", 0),
            }
            changed.append("position")

        if "softwareVer" in reported:
            self.software_version = reported["softwareVer"]
            changed.append("software_version")

        if "name" in reported:
            self.name = reported["name"]
            changed.append("name")

        return changed

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "phase": self.phase,
            "battery": self.battery,
            "bin_present": self.bin_present,
            "bin_full": self.bin_full,
            "position": self.position,
            "mission_id": self.mission_id,
            "error": self.error,
            "software_version": self.software_version,
            "name": self.name,
        }


class RoombaMQTT:
    def __init__(
        self,
        ip: str,
        blid: str,
        password: str,
        port: int = 8883,
        on_state_change: Callable[[RobotState, list[str]], None] | None = None,
    ) -> None:
        self.ip = ip
        self.blid = blid
        self.password = password
        self.port = port
        self.on_state_change = on_state_change
        self.state = RobotState()
        self._connected = False

        self._client = mqtt.Client(
            client_id=blid,
            protocol=mqtt.MQTTv311,
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        )
        self._client.username_pw_set(blid, password)

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._client.tls_set_context(ctx)

        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message
        self._client.on_disconnect = self._on_disconnect

    def connect(self) -> None:
        logger.info("Connecting to Roomba at %s:%d", self.ip, self.port)
        self._client.connect(self.ip, self.port, keepalive=60)
        self._client.loop_start()

    def disconnect(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def _on_connect(self, client, userdata, flags, rc, properties=None) -> None:
        if rc == 0:
            logger.info("Connected to Roomba")
            self._connected = True
            client.subscribe(f"$aws/things/{self.blid}/shadow/update")
            client.publish(f"$aws/things/{self.blid}/shadow/get", "", qos=0)
        else:
            logger.error("Connection failed with rc=%d", rc)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            payload = json.loads(msg.payload.decode())
            changed = self.state.apply_delta(payload)
            if changed and self.on_state_change:
                self.on_state_change(self.state, changed)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            logger.warning("Failed to parse MQTT message: %s", e)

    def _on_disconnect(self, client, userdata, flags, rc, properties=None) -> None:
        self._connected = False
        if rc != 0:
            logger.warning("Unexpected disconnect (rc=%d), will auto-reconnect", rc)

    def build_command(self, command: str, params: dict | None = None) -> dict:
        cmd: dict[str, Any] = {
            "command": command,
            "time": int(time.time()),
            "initiator": "localApp",
        }

        if command == "cleanRoom" and params:
            cmd["command"] = "start"
            cmd["params"] = {
                "pmap_id": params["pmap_id"],
                "user_pmapv_id": params.get("user_pmapv_id", ""),
                "regions": params["regions"],
            }
        return cmd

    def send_command(self, command: str, params: dict | None = None) -> None:
        cmd = self.build_command(command, params)
        self._client.publish("cmd", json.dumps(cmd), qos=0)
        logger.info("Sent command: %s", command)
