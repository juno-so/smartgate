# Smartgate
Closed-loop IoT + Cloud dynamic gate routing system for stadium crowd management (INPT Cloud & IoT Engineering Project).

## Architecture
1. **Edge (`edge/`)**: Simulated or ESP32 sensor nodes publishing queue telemetry via MQTT every 5 s.
2. **Backend (`backend/`)**: Eclipse Mosquitto + FastAPI + SQLite computing EWMA-smoothed Little's Law wait times (`W = L / λ`).
3. **Engine (`engine/`)**: Hard safety/segregation filtering + Softmin multi-objective routing + discrete-event benchmark simulation.
4. **Dashboard (`dashboard/`)**: Live Streamlit Control Room + Fan Ticket Routing preview.

## Quickstart (Local Zero-Cost Stack)
1. Start MQTT Broker: `mosquitto -c backend/mosquitto.conf -v`
2. Start Backend API: `uvicorn backend.server:app --reload --port 8000`
3. Start Virtual Gate Sensors: `python edge/virtual_fleet.py`
4. Start Control Room UI: `streamlit run dashboard/app.py`
