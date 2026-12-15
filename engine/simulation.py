import random
from collections import deque
import numpy as np
import pandas as pd
from baseline import load_venue, route_static
from router import RouterConfig, route_dynamic


def generate_arrival_trace(total_fans: int = 6000, duration_min: int = 120, seed: int = 42) -> list[dict]:
    """Generates a realistic pre-kickoff arrival wave (heaviest in final 45 min)."""
    rng = random.Random(seed)
    sections = ["section_101", "section_102", "section_103"]
    arrivals = []

    for fan_id in range(total_fans):
        # Triangular distribution peaking near minute 95 (25 min before kickoff)
        t_min = rng.triangular(0, duration_min, duration_min * 0.80)
        arrivals.append({
            "fan_id": fan_id,
            "arrival_s": int(t_min * 60),
            "section": rng.choice(sections),
            "row": rng.randint(1, 60),
            "accessible": rng.random() < 0.05,  # 5% reduced mobility
            "complies": rng.random() < 0.75,    # 75% compliance rate (Assumption A4)
        })

    arrivals.sort(key=lambda x: x["arrival_s"])
    return arrivals


def run_policy(mode: str, arrivals: list[dict], venue: dict, seed: int = 42) -> dict:
    """Simulates second-by-second queue progression for Cluster N under STATIC or DYNAMIC routing."""
    rng = random.Random(seed)
    n_gates = {g["gate_id"]: g for g in venue["gates"] if g["cluster"] == "N"}
    queues = {gid: deque() for gid in n_gates}
    recent_assignments = {gid: deque() for gid in n_gates}
    service_carry = {gid: 0.0 for gid in n_gates}

    wait_times = []
    walk_efforts = []
    peak_queues = {gid: 0 for gid in n_gates}
    imbalance_samples = []

    idx = 0
    total_fans = len(arrivals)
    max_time_s = 150 * 60  # 120m arrival window + 30m drain buffer
    dt = 5  # 5-second simulation step matching telemetry cadence

    for t in range(0, max_time_s, dt):
        # 1. Build live gate state snapshot
        live_gates = {}
        for gid, g in n_gates.items():
            # Purge assignments older than 5 minutes (300 s)
            while recent_assignments[gid] and (t - recent_assignments[gid][0]) > 300:
                recent_assignments[gid].popleft()

            nom_rate = g["lanes"] * g["nominal_rate_per_lane_min"]
            q_len = len(queues[gid])
            est_wait = (q_len / nom_rate) * 60.0
            live_gates[gid] = {
                "status": "operational",
                "queue_people_est": q_len,
                "service_rate_per_min": nom_rate,
                "estimated_wait_seconds": est_wait,
                "assigned_last_5min": len(recent_assignments[gid]),
                "last_seen": t,
            }

        # 2. Route arriving fans in [t, t + dt)
        while idx < total_fans and arrivals[idx]["arrival_s"] < t + dt:
            fan = arrivals[idx]
            idx += 1

            static_choice = route_static(fan, venue)["recommended_gate"]
            if mode == "DYNAMIC":
                dyn_res = route_dynamic(fan, venue, live_gates, now_ts=t, config=RouterConfig(), rng=rng)
                rec_gate = dyn_res.get("recommended_gate", static_choice)
                # Respect compliance rate p=0.75 (accessible fans always follow step-free gate)
                chosen_gate = rec_gate if (fan["complies"] or fan["accessible"]) else static_choice
            else:
                chosen_gate = static_choice

            queues[chosen_gate].append(fan["arrival_s"])
            recent_assignments[chosen_gate].append(t)
            walk_efforts.append(n_gates[chosen_gate]["effective_weight_w"])

        # 3. Process turnstile departures over dt seconds
        for gid, g in n_gates.items():
            nom_rate_per_sec = (g["lanes"] * g["nominal_rate_per_lane_min"]) / 60.0
            # Add slight realistic throughput jitter (+/- 10%)
            actual_rate = nom_rate_per_sec * rng.uniform(0.90, 1.10)
            service_carry[gid] += actual_rate * dt
            served = int(service_carry[gid])
            service_carry[gid] -= served

            for _ in range(min(served, len(queues[gid]))):
                arr_t = queues[gid].popleft()
                wait_times.append(max(0, t - arr_t))

            peak_queues[gid] = max(peak_queues[gid], len(queues[gid]))

        # Record queue imbalance during peak window (min 45 to 115)
        if 45 * 60 <= t <= 115 * 60:
            q_vals = [len(queues[gid]) for gid in n_gates]
            if np.mean(q_vals) > 5:
                imbalance_samples.append(float(np.std(q_vals) / np.mean(q_vals)))

    return {
        "Mode": mode,
        "Mean Wait (s)": round(float(np.mean(wait_times)), 1),
        "P95 Wait (s)": round(float(np.percentile(wait_times, 95)), 1),
        "Max Wait (s)": round(float(np.max(wait_times)), 1),
        "Peak Single Queue (people)": max(peak_queues.values()),
        "Queue Imbalance (CV)": round(float(np.mean(imbalance_samples)), 3),
        "Mean Walk Effort (w)": round(float(np.mean(walk_efforts)), 1),
    }


if __name__ == "__main__":
    venue = load_venue()
    trace = generate_arrival_trace(total_fans=6000, duration_min=120, seed=42)

    res_static = run_policy("STATIC", trace, venue, seed=42)
    res_dynamic = run_policy("DYNAMIC", trace, venue, seed=42)

    df = pd.DataFrame([res_static, res_dynamic])
    print("\n=== SMARTGATE AL MADINA — CLUSTER N INGRESS BENCHMARK (6,000 FANS) ===")
    print(df.to_string(index=False))

    reduction = (1.0 - res_dynamic["Mean Wait (s)"] / res_static["Mean Wait (s)"]) * 100
    print(f"\nHeadline Result: Mean wait time reduced by {reduction:.1f}% under Dynamic SmartGate routing.")