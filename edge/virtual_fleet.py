import json
import random
import time
from pathlib import Path
import paho.mqtt.client as mqtt

BROKER_HOST = "127.0.0.1"
BROKER_PORT = 1883
PUBLISH_INTERVAL_S = 5

VENUE_PATH = Path(__file__).resolve().parent.parent / "shared" / "venue_model.json"

# Initial synthetic queue depths (people) and total throughput ranges (people/min)
INITIAL_STATE = {
    "gate_n1": {"queue": 75, "rate_band": (70, 84)},  # Congested gate to trigger dynamic diversion
    "gate_n2": {"queue": 12, "rate_band": (82, 92)},  # Lightly loaded alternative
    "gate_n3": {"queue": 20, "rate_band": (80, 90)},  # Moderate alternative
    "gate_w1": {"queue": 6,  "rate_band": (60, 72)},  # VIP contrast
    "gate_w2": {"queue": 8,  "rate_band": (25, 32)},  # Media contrast
}


def load_gates() -> list[dict]:
    with open(VENUE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gates"]


def main():
    gates = load_gates()
    state = {gid: dict(cfg) for gid, cfg in INITIAL_STATE.items()}

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="smartgate-virtual-fleet")
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
    client.loop_start()

    print(f"[EDGE] Connected to MQTT {BROKER_HOST}:{BROKER_PORT}. Publishing every {PUBLISH_INTERVAL_S}s...")

    try:
        while True:
            now_ts = int(time.time())
            for g in gates:
                gid = g["gate_id"]
                cluster = g["cluster"]
                sim = state.setdefault(gid, {"queue": 15, "rate_band": (40, 50)})

                # Realistic random walk for queue depth
                sim["queue"] = max(0, min(160, sim["queue"] + random.randint(-7, 9)))
                rate = random.randint(*sim["rate_band"])
                # VL53L0X near-field proxy (clamped to sensor's 200 cm physical limit)
                near_field_cm = min(200, max(15, sim["queue"] * 2 + random.randint(-4, 4)))

                payload = {
                    "gate_id": gid,
                    "cluster": cluster,
                    "timestamp": now_ts,
                    "queue_length_cm": near_field_cm,
                    "queue_people_est": sim["queue"],
                    "people_passed_last_min": rate,
                    "turnstile_status": "operational",
                    "screening_status": "operational",
                    "battery_voltage": 4.2,
                    "rssi": random.randint(-66, -48),
                    "firmware_version": "0.1.0-virtual",
                }
                topic = f"stadium/al_madina/{cluster.lower()}/{gid}/telemetry"
                client.publish(topic, json.dumps(payload), qos=1)

            print(
                f"[{time.strftime('%H:%M:%S')}] Sent telemetry | "
                f"N1={state['gate_n1']['queue']}p, N2={state['gate_n2']['queue']}p, N3={state['gate_n3']['queue']}p"
            )
            time.sleep(PUBLISH_INTERVAL_S)
    except KeyboardInterrupt:
        print("\n[EDGE] Stopping virtual fleet...")
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()