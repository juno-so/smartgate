# SmartGate Al Madina — Dynamic Crowd-Routing System

Real-time IoT & cloud ingress routing prototype for **Stade Al Madina (Rabat)** ahead of the 2030 FIFA World Cup. SmartGate balances queue wait times, walking/stair effort ($w = d + 2.5h$), row anchors, and anti-herding load penalties across perimeter gates while enforcing hard safety and accessibility invariants.

## Architecture

```text
[Edge Layer: ESP32 HAL / Virtual Fleet]
       │  MQTT JSON (QoS 1, 5s cadence)
       ▼
[Broker: Eclipse Mosquitto (localhost:1883)]
       │
       ▼
[Backend: FastAPI + EWMA + Little's Law + SQLite WAL]
       │  GET /state  &  GET /route
       ▼
[Routing Engine: Softmin + Safety Invariants]  ───►  [Control Room UI: Streamlit]
