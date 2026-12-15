# SmartGate Al Madina — Dynamic Crowd-Routing System

[![SmartGate Safety & Smoke CI](../../actions/workflows/safety.yml/badge.svg)](../../actions/workflows/safety.yml)

Real-time IoT & cloud ingress routing prototype for **Stade Al Madina (Rabat)** ahead of the 2030 FIFA World Cup. SmartGate balances live queue wait times, walking/stair effort ($w = d + 2.5h$), gate-anchored row steering, and anti-herding load penalties across perimeter gates while enforcing hard safety and accessibility invariants.

## Architecture

```text
[Edge Layer: ESP32 HAL / Virtual Fleet]
       │  MQTT JSON (QoS 1, 5s cadence, boot_id/seq dedup)
       ▼
[Broker: Eclipse Mosquitto (localhost:1883)]
       │
       ▼
[Backend: FastAPI + EWMA + Little's Law + SQLite WAL]
       │  GET /state  &  GET /route (?dry_run=true)
       ▼
[Routing Engine: Softmin + Safety Invariants]  ───►  [Control Room UI: Streamlit]
