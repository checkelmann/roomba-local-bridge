#!/usr/bin/env bashio

# Pass SUPERVISOR_TOKEN to Python (may not be set yet)
export SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN:-}"

export DB_PATH="/data/roomba.db"
export DATA_DIR="/data"

# Try to get robot IP from config
ROBOT_IP=$(bashio::config 'robot_ip' 2>/dev/null || echo "")
export ROBOT_IP

# Get MQTT service credentials from Supervisor
if bashio::services.available "mqtt" 2>/dev/null; then
    MQTT_HOST=$(bashio::services mqtt "host" 2>/dev/null || echo "")
    MQTT_PORT=$(bashio::services mqtt "port" 2>/dev/null || echo "1883")
    MQTT_USERNAME=$(bashio::services mqtt "username" 2>/dev/null || echo "")
    MQTT_PASSWORD=$(bashio::services mqtt "password" 2>/dev/null || echo "")
    export MQTT_HOST MQTT_PORT MQTT_USERNAME MQTT_PASSWORD
    bashio::log.info "MQTT service: host=${MQTT_HOST} port=${MQTT_PORT} user=${MQTT_USERNAME}"
else
    bashio::log.warning "MQTT service not available via bashio, will try Supervisor API from Python"
fi

bashio::log.info "Starting Roomba Local Bridge for robot at ${ROBOT_IP}"

exec python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8099
