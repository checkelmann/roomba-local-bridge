import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.mqtt_client import RoombaMQTT, RobotState


def test_robot_state_initial():
    state = RobotState()
    assert state.status == "unknown"
    assert state.battery == 0
    assert state.bin_full is False
    assert state.phase == "unknown"


def test_robot_state_update_from_delta():
    state = RobotState()
    delta = {
        "state": {
            "reported": {
                "batPct": 85,
                "bin": {"present": True, "full": False},
                "cleanMissionStatus": {
                    "phase": "run",
                    "cycle": "clean",
                    "error": 0,
                    "mssnM": "01ABC",
                    "initiator": "localApp",
                },
                "pose": {"point": {"x": 150, "y": -200}, "theta": 90},
            }
        }
    }
    state.apply_delta(delta)
    assert state.battery == 85
    assert state.bin_full is False
    assert state.phase == "run"
    assert state.position == {"x": 150, "y": -200, "theta": 90}
    assert state.mission_id == "01ABC"


def test_build_clean_room_command():
    mqtt = RoombaMQTT.__new__(RoombaMQTT)
    cmd = mqtt.build_command("cleanRoom", {
        "pmap_id": "pmap123",
        "user_pmapv_id": "upmapv456",
        "regions": [{"region_id": "room1", "type": "rid"}],
    })
    assert cmd["command"] == "start"
    assert cmd["initiator"] == "localApp"
    assert "regions" in cmd["params"]
    assert cmd["params"]["pmap_id"] == "pmap123"


def test_build_simple_commands():
    mqtt = RoombaMQTT.__new__(RoombaMQTT)
    for cmd_name in ["start", "stop", "pause", "resume", "dock"]:
        cmd = mqtt.build_command(cmd_name)
        assert cmd["command"] == cmd_name
        assert "time" in cmd
        assert cmd["initiator"] == "localApp"
