import json
import sqlite3
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import paho.mqtt.client as mqtt
from fastapi import FastAPI, HTTPException, Query

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "engine"))
sys.path.append(str(Path(__file__).resolve().parent))

from baseline import load_venue
from router import route_dynamic
from ingest_core import compute_gate_state

DB_PATH = Path(__file__).resolve().parent / "smartgate.db"
MQTT_HOST = "127.0.0.1"
MQTT_PORT = 1883
MQTT_TOPIC = "stadium/al_madina/+/+/telemetry"

venue = load_venue(ROOT / "shared" / "venue_model.json")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS gate_state (
                gate_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                gate_id TEXT NOT NULL,
                ts INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS hold_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cluster TEXT NOT NULL,
                reason TEXT NOT NULL,
                ts INTEGER NOT NULL
            )
        """)


def get_all_live_gates() -> dict[str, dict]:
    now_ts = int(time.time())
    gates = {}
    with get_db() as conn:
        rows = conn.execute("SELECT gate_id, state_json FROM gate_state").fetchall()
        for gid, raw in rows:
            state = json.loads(raw)
            count_5m = conn.execute(
                "SELECT COUNT(*) FROM assignments WHERE gate_id = ? AND ts >= ?",
                (gid, now_ts - 300),
            ).fetchone()[0]
            state["assigned_last_5min"] = count_5m
            gates[gid] = state
    return gates


def on_mqtt_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        required = {"gate_id", "cluster", "timestamp", "queue_people_est", "people_passed_last_min"}
        if not required.issubset(payload.keys()):
            print(f"[INGEST] Rejected malformed payload: {payload}")
            return

        gid = str(payload["gate_id"])
        now_ts = int(time.time())
        with get_db() as conn:
            row = conn.execute("SELECT state_json FROM gate_state WHERE gate_id = ?", (gid,)).fetchone()
            prev = json.loads(row[0]) if row else None
            updated = compute_gate_state(payload, prev, now_ts)
            conn.execute(
                "INSERT OR REPLACE INTO gate_state (gate_id, state_json) VALUES (?, ?)",
                (gid, json.dumps(updated)),
            )
        print(f"[INGEST] {gid} -> queue={updated['queue_people_est']}p | wait={updated['estimated_wait_seconds']}s")
    except Exception as exc:
        print(f"[INGEST ERROR] {exc}")


mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="smartgate-backend-ingest")
mqtt_client.on_message = on_mqtt_message


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    mqtt_client.subscribe(MQTT_TOPIC, qos=1)
    mqtt_client.loop_start()
    yield
    mqtt_client.loop_stop()
    mqtt_client.disconnect()


app = FastAPI(title="SmartGate Al Madina — Backend API", lifespan=lifespan)


@app.get("/state")
def get_state():
    now_ts = int(time.time())
    live = get_all_live_gates()
    merged_gates = []
    alerts = []

    for g in venue["gates"]:
        gid = g["gate_id"]
        lg = live.get(gid, {
            "queue_people_est": 0,
            "service_rate_per_min": g["lanes"] * g["nominal_rate_per_lane_min"],
            "estimated_wait_seconds": 0.0,
            "status": "offline",
            "last_seen": 0,
            "assigned_last_5min": 0,
        })
        merged_gates.append({**g, "base_weight_w": g["effective_weight_w"], **lg})
        if lg.get("estimated_wait_seconds", 0) > 180:
            alerts.append({"gate_id": gid, "severity": "warning", "message": "Wait exceeds 180 s"})

    with get_db() as conn:
        recent_holds = conn.execute(
            "SELECT cluster, COUNT(*) FROM hold_events WHERE ts >= ? GROUP BY cluster",
            (now_ts - 300,),
        ).fetchall()
        for cluster_id, cnt in recent_holds:
            alerts.append({
                "gate_id": f"CLUSTER_{cluster_id}",
                "severity": "critical",
                "message": f"{cnt} fan(s) held at concourse in last 5 min — inspect accessible/stale gates",
            })

    return {
        "event_id": "wc2030_group_rabat_01",
        "generated_at": now_ts,
        "mode": "dynamic",
        "gates": merged_gates,
        "alerts": alerts,
    }


@app.get("/route")
def get_route(
    section: str = Query(..., example="section_101"),
    row: int = Query(1, ge=1),
    accessible: bool = Query(False),
    dry_run: bool = Query(False),
):
    now_ts = int(time.time())
    live = get_all_live_gates()
    decision = route_dynamic(
        {"section": section, "row": row, "accessible": accessible},
        venue,
        live,
        now_ts=now_ts,
    )
    if decision.get("status") == "error":
        raise HTTPException(status_code=400, detail=decision["reason"])

    if not dry_run:
        with get_db() as conn:
            if decision.get("status") == "routed":
                conn.execute(
                    "INSERT INTO assignments (gate_id, ts) VALUES (?, ?)",
                    (decision["recommended_gate"], now_ts),
                )
            elif decision.get("status") == "hold":
                conn.execute(
                    "INSERT INTO hold_events (cluster, reason, ts) VALUES (?, ?, ?)",
                    (decision.get("cluster", "?"), decision["reason"], now_ts),
                )
    return decision