#!/usr/bin/env bashio

ROBOT_IP=$(bashio::config 'robot_ip')
export ROBOT_IP

exec python -m uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8099
