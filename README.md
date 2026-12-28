# Roomba Local Bridge

Local-first Home Assistant Add-on for iRobot Roomba control. One-time cloud import, then fully local MQTT operation — no ongoing cloud dependency.

## Features

- **One-time cloud import** — Fetches maps, room names, region IDs, and favorites from iRobot cloud
- **Local MQTT control** — Communicates directly with your Roomba via local MQTT (dorita980 protocol)
- **Room management** — Rename, split, and merge rooms locally
- **Favorites** — Create cleaning presets for room groups
- **Web-based map editor** — Visual room editing with canvas-based map viewer
- **REST API** — Full API for Home Assistant and automation integration
- **HA Custom Card** — Lovelace card with room chips and robot control

## Supported Robots

- iRobot Roomba Combo j7+ (sapphire) — primary target
- Other WiFi-enabled Roomba models using the dorita980 local MQTT protocol

## Installation

### As Home Assistant Add-on

1. Add this repository to your Home Assistant Add-on store
2. Install "Roomba Local Bridge"
3. Configure your robot's IP address
4. Start the add-on and open the Web UI
5. Run the one-time cloud import to fetch your maps and rooms

### Manual / Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Set environment variables
export ROBOT_IP=192.168.0.8
export DB_PATH=./roomba.db
export DATA_DIR=./data

python -m app.main
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/robot` | Robot status |
| POST | `/api/robot/command` | Send command (start/stop/pause/resume/dock) |
| POST | `/api/robot/clean` | Clean specific rooms |
| GET | `/api/robot/stream` | SSE state stream |
| GET | `/api/maps` | List maps |
| GET | `/api/maps/{id}` | Map detail with rooms |
| GET | `/api/maps/{id}/image` | Map bitmap PNG |
| GET | `/api/rooms` | List rooms |
| PUT | `/api/rooms/{id}` | Update room (name, polygon, color) |
| POST | `/api/rooms/merge` | Merge rooms |
| POST | `/api/rooms/split` | Split room |
| GET/POST | `/api/favorites` | List/create favorites |
| PUT/DELETE | `/api/favorites/{id}` | Update/delete favorite |
| GET | `/api/missions` | Mission history |
| POST | `/api/cloud/import` | Trigger cloud import |
| GET | `/api/cloud/status` | Import status |

## Testing

```bash
source .venv/bin/activate
python -m pytest tests/ -v
```

## License

MIT
