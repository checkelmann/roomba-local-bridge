#!/usr/bin/env bashio

# Pass SUPERVISOR_TOKEN to Python (may not be set yet)
export SUPERVISOR_TOKEN="${SUPERVISOR_TOKEN:-}"

export DB_PATH="/data/roomba.db"
export DATA_DIR="/data"

# Try to get config from Supervisor
ROBOT_IP=$(bashio::config 'robot_ip' 2>/dev/null || echo "192.168.0.8")
export ROBOT_IP

# MQTT config: try bashio services first, then addon config, then defaults
if bashio::services.available "mqtt" 2>/dev/null; then
    MQTT_HOST=$(bashio::services mqtt "host" 2>/dev/null || echo "")
    MQTT_PORT=$(bashio::services mqtt "port" 2>/dev/null || echo "")
    MQTT_USERNAME=$(bashio::services mqtt "username" 2>/dev/null || echo "")
    MQTT_PASSWORD=$(bashio::services mqtt "password" 2>/dev/null || echo "")
    if [[ -n "${MQTT_HOST}" && -n "${MQTT_USERNAME}" ]]; then
        export MQTT_HOST MQTT_PORT MQTT_USERNAME MQTT_PASSWORD
        bashio::log.info "MQTT from service: host=${MQTT_HOST} port=${MQTT_PORT} user=${MQTT_USERNAME}"
    fi
fi

# If service didn't work, try addon config
if [[ -z "${MQTT_USERNAME:-}" ]]; then
    MQTT_HOST=$(bashio::config 'mqtt_host' 2>/dev/null || echo "core-mosquitto")
    MQTT_PORT=$(bashio::config 'mqtt_port' 2>/dev/null || echo "1883")
    MQTT_USERNAME=$(bashio::config 'mqtt_username' 2>/dev/null || echo "")
    MQTT_PASSWORD=$(bashio::config 'mqtt_password' 2>/dev/null || echo "")
    export MQTT_HOST MQTT_PORT MQTT_USERNAME MQTT_PASSWORD
    if [[ -n "${MQTT_USERNAME}" ]]; then
        bashio::log.info "MQTT from config: host=${MQTT_HOST} port=${MQTT_PORT} user=${MQTT_USERNAME}"
    else
        bashio::log.warning "No MQTT credentials found - set mqtt_username/mqtt_password in addon config"
    fi
fi

bashio::log.info "Starting Roomba Local Bridge for robot at ${ROBOT_IP}"

exec python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8099
