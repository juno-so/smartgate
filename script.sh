#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

echo "=================================================="
echo "   SmartGate Al Madina — One-Command Launcher"
echo "=================================================="

if [ ! -d ".venv" ]; then
    echo "[1/3] First-time setup: creating .venv and installing packages..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install --upgrade pip
    pip install -r engine/requirements.txt -r edge/requirements.txt -r backend/requirements.txt -r dashboard/requirements.txt
else
    echo "[1/3] Activating existing .venv..."
    source .venv/bin/activate
fi

port_1883_in_use() {
    if command -v ss >/dev/null 2>&1; then
        ss -tln | grep -q ":1883 "
    elif command -v lsof >/dev/null 2>&1; then
        lsof -i :1883 >/dev/null 2>&1
    else
        return 1
    fi
}

STARTED_MOSQUITTO=0
if ! port_1883_in_use; then
    echo "[2/3] Starting local Mosquitto MQTT broker..."
    mosquitto -c backend/mosquitto.conf > /tmp/smartgate_mosquitto.log 2>&1 &
    MOSQUITTO_PID=$!
    STARTED_MOSQUITTO=1
    sleep 1
else
    echo "[2/3] Mosquitto MQTT broker already running on port 1883."
fi

cleanup() {
    echo ""
    echo "[SHUTDOWN] Stopping backend, edge sensors, and local broker..."
    kill $BACKEND_PID $EDGE_PID 2>/dev/null || true
    if [ "$STARTED_MOSQUITTO" -eq 1 ]; then
        kill $MOSQUITTO_PID 2>/dev/null || true
    fi
    exit 0
}
trap cleanup SIGINT SIGTERM EXIT

echo "[3/3] Launching FastAPI backend, virtual fleet, and Control Room UI..."
uvicorn backend.server:app --port 8000 > /tmp/smartgate_backend.log 2>&1 &
BACKEND_PID=$!
sleep 2

python edge/virtual_fleet.py > /tmp/smartgate_edge.log 2>&1 &
EDGE_PID=$!

streamlit run dashboard/app.py