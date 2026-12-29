#!/usr/bin/env bashio

ROBOT_IP=$(bashio::config 'robot_ip')
export ROBOT_IP
export DB_PATH="/data/roomba.db"
export DATA_DIR="/data"

# Pass SUPERVISOR_TOKEN to Python
export SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN}"

# Get MQTT service credentials from Supervisor and pass as env vars
if bashio::services.available "mqtt"; then
    export MQTT_HOST=$(bashio::services mqtt "host")
    export MQTT_PORT=$(bashio::services mqtt "port")
    export MQTT_USERNAME=$(bashio::services mqtt "username")
    export MQTT_PASSWORD=$(bashio::services mqtt "password")
    bashio::log.info "MQTT service: host=${MQTT_HOST} port=${MQTT_PORT} user=${MQTT_USERNAME}"
else
    bashio::log.warning "MQTT service not available via Supervisor"
fi

bashio::log.info "Starting Roomba Local Bridge for robot at ${ROBOT_IP}"

exec python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8099
