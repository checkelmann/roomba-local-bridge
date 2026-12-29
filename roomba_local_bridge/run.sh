#!/bin/bash
set -e

export DB_PATH="/data/roomba.db"
export DATA_DIR="/data"
export SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN:-}"

# Read config from /data/options.json (always created by HA Supervisor)
if [ -f /data/options.json ]; then
    export ROBOT_IP=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('robot_ip','192.168.0.8'))")
    export MQTT_HOST=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('mqtt_host','core-mosquitto'))")
    export MQTT_PORT=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('mqtt_port',1883))")
    export MQTT_USERNAME=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('mqtt_username',''))")
    export MQTT_PASSWORD=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('mqtt_password',''))")
    echo "INFO: Config loaded: robot_ip=${ROBOT_IP} mqtt_host=${MQTT_HOST} mqtt_port=${MQTT_PORT} mqtt_user=${MQTT_USERNAME}"
else
    export ROBOT_IP="192.168.0.8"
    echo "WARNING: /data/options.json not found, using defaults"
fi

echo "INFO: Starting Roomba Local Bridge for robot at ${ROBOT_IP}"

exec python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8099
