#!/usr/bin/env bash
set -e

# Always run from the repository root regardless of where the script is called
cd "$(dirname "$0")"

echo "=================================================="
echo "   SmartGate Al Madina — One-Command Launcher"
echo "=================================================="

# 1. Create .venv and install dependencies ONLY if .venv doesn't exist yet
if [ ! -d ".venv" ]; then
    echo "[1/4] First-time setup: creating .venv and installing packages..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install --upgrade pip
    pip install -r engine/requirements.txt -r edge/requirements.txt -r backend/requirements.txt -r dashboard/requirements.txt
else
    echo "[1/4] Activating existing .venv..."
    source .venv/bin/activate
fi

# 2. Ensure Mosquitto MQTT broker is listening on port 1883
if ! ss -tln | grep -q ":1883 "; then
    echo "[2/4] Starting local Mosquitto MQTT broker..."
    mosquitto -c backend/mosquitto.conf -d
else
    echo "[2/4] Mosquitto MQTT broker already running on port 1883."
fi

# Cleanup trap: kills background processes cleanly when you press Ctrl+C
cleanup() {
    echo ""
    echo "[SHUTDOWN] Stopping backend API and virtual sensors..."
    kill $BACKEND_PID $EDGE_PID 2>/dev/null || true
    exit 0
}
trap cleanup SIGINT SIGTERM EXIT

# 3. Start FastAPI Backend & Virtual Edge Fleet in background
echo "[3/4] Starting FastAPI backend (port 8000) & virtual gate sensors..."
uvicorn backend.server:app --port 8000 > /tmp/smartgate_backend.log 2>&1 &
BACKEND_PID=$!
sleep 2

python edge/virtual_fleet.py > /tmp/smartgate_edge.log 2>&1 &
EDGE_PID=$!

# 4. Launch Streamlit Dashboard in foreground
echo "[4/4] Launching Control Room UI (Press Ctrl+C to stop everything)..."
echo "      (Logs saved to /tmp/smartgate_backend.log and /tmp/smartgate_edge.log)"
streamlit run dashboard/app.py