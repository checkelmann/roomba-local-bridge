#!/usr/bin/env bashio

ROBOT_IP=$(bashio::config 'robot_ip')
export ROBOT_IP
export DB_PATH="/data/roomba.db"
export DATA_DIR="/data"

bashio::log.info "Starting Roomba Local Bridge for robot at ${ROBOT_IP}"

exec python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8099
