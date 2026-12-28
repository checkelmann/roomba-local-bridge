from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    robot_ip: str = "192.168.0.8"
    mqtt_port: int = 8883
    db_path: str = "/data/roomba.db"
    web_port: int = 8099
    data_dir: str = "/data"

    @classmethod
    def load(cls) -> Settings:
        options_path = Path("/data/options.json")
        if options_path.exists():
            with open(options_path) as f:
                opts = json.load(f)
            return cls(
                robot_ip=opts.get("robot_ip", cls.robot_ip),
                db_path=opts.get("db_path", cls.db_path),
            )
        return cls(
            robot_ip=os.getenv("ROBOT_IP", cls.robot_ip),
            db_path=os.getenv("DB_PATH", cls.db_path),
            data_dir=os.getenv("DATA_DIR", cls.data_dir),
        )
