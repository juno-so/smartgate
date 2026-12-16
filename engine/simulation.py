import json
import random
from collections import deque
from pathlib import Path
import numpy as np
import pandas as pd
from baseline import load_venue, route_static, route_static_greedy
from router import RouterConfig, route_dynamic

ROOT = Path(__file__).resolve().parent.parent
BENCHMARK_OUT = ROOT / "docs" / "benchmark_results.json"


def generate_arrival_trace(total_fans: int = 18000, duration_min: int = 120, venue: dict | None = None, seed: int = 42) -> list[dict]:
    venue = venue or load_venue()
    rng = random.Random(seed)
    n_sections = venue["clusters"]["N"]["sections"]
    sec_names = list(n_sections.keys())
    arrivals = []

    for fan_id in range(total_fans):
        t_min = rng.triangular(0, duration_min, duration_min * 0.80)
        sec = rng.choice(sec_names)
        r_min, r_max = n_sections[sec]["rows"]
        arrivals.append({
            "fan_id": fan_id,
            "arrival_s": int(t_min * 60),
            "section": sec,
            "row": rng.randint(r_min, r_max),
            "accessible": rng.random() < 0.05,
        })

    arrivals.sort(key=lambda x: x["arrival_s"])
    return arrivals


def run_policy(mode: str, arrivals: list[dict], venue: dict, compliance: float = 0.75, seed: int = 42) -> dict:
    """Simulates Cluster N ingress with paired RNG streams for routing, compliance, and service jitter."""
    rng_route = random.Random(seed)
    rng_comp = random.Random(seed + 1)
    rng_serv = random.Random(seed + 2)

    n_gates = {g["gate_id"]: g for g in venue["gates"] if g["cluster"] == "N"}
    queues = {gid: deque() for gid in n_gates}
    recent_assignments = {gid: deque() for gid in n_gates}
    service_carry = {gid: 0.0 for gid in n_gates}

    wait_times = []
    walk_efforts = []
    peak_queues = {gid: 0 for gid in n_gates}
    assigned_counts = {gid: 0 for gid in n_gates}
    imbalance_samples = []
    holds = 0

    idx = 0
    total_fans = len(arrivals)
    max_time_s = 150 * 60
    dt = 5

    for t in range(0, max_time_s, dt):
        live_gates = {}
        for gid, g in n_gates.items():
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

        while idx < total_fans and arrivals[idx]["arrival_s"] < t + dt:
            fan = arrivals[idx]
            idx += 1

            printed_gate = route_static(fan, venue)["recommended_gate"]
            if mode == "DYNAMIC":
                dyn_res = route_dynamic(fan, venue, live_gates, now_ts=t, config=RouterConfig(), rng=rng_route)
                if dyn_res.get("status") != "routed":
                    holds += 1
                    chosen_gate = printed_gate
                else:
                    rec_gate = dyn_res["recommended_gate"]
                    complies = rng_comp.random() < compliance
                    chosen_gate = rec_gate if (complies or fan["accessible"]) else printed_gate
            elif mode == "STATIC_GREEDY":
                chosen_gate = route_static_greedy(fan, venue)["recommended_gate"]
            else:
                chosen_gate = printed_gate

            queues[chosen_gate].append(fan["arrival_s"])
            recent_assignments[chosen_gate].append(t)
            assigned_counts[chosen_gate] += 1
            walk_efforts.append(n_gates[chosen_gate]["effective_weight_w"])

        for gid, g in n_gates.items():
            nom_rate_per_sec = (g["lanes"] * g["nominal_rate_per_lane_min"]) / 60.0
            actual_rate = nom_rate_per_sec * rng_serv.uniform(0.90, 1.10)
            service_carry[gid] += actual_rate * dt
            served = int(service_carry[gid])
            service_carry[gid] -= served

            for _ in range(min(served, len(queues[gid]))):
                arr_t = queues[gid].popleft()
                wait_times.append(max(0, t - arr_t))

            peak_queues[gid] = max(peak_queues[gid], len(queues[gid]))

        if 45 * 60 <= t <= 115 * 60:
            q_vals = [len(queues[gid]) for gid in n_gates]
            if np.mean(q_vals) > 5:
                imbalance_samples.append(float(np.std(q_vals) / np.mean(q_vals)))

    unserved = sum(len(q) for q in queues.values())
    return {
        "Policy": mode,
        "Mean Wait (s)": round(float(np.mean(wait_times)), 1) if wait_times else 0.0,
        "P95 Wait (s)": round(float(np.percentile(wait_times, 95)), 1) if wait_times else 0.0,
        "Max Wait (s)": round(float(np.max(wait_times)), 1) if wait_times else 0.0,
        "Peak Queue": max(peak_queues.values()),
        "Imbalance (CV)": round(float(np.mean(imbalance_samples)), 3) if imbalance_samples else None,
        "Mean Effort (w)": round(float(np.mean(walk_efforts)), 2),
        "Holds": holds,
        "Unserved": unserved,
        "Gate Peaks": dict(peak_queues),
        "Gate Assigned": dict(assigned_counts),
    }


if __name__ == "__main__":
    venue = load_venue()
    seeds = [7, 19, 42, 73, 101, 123, 256, 555, 999, 2026]

    # 1. Multi-Seed Paired Benchmark (10 seeds, 18,000 fans, p=0.75)
    mean_reds, p95_reds, peak_reds, effort_deltas = [], [], [], []
    for s in seeds:
        tr = generate_arrival_trace(total_fans=18000, duration_min=120, venue=venue, seed=s)
        st_r = run_policy("STATIC_PRINTED", tr, venue, seed=s)
        dy_r = run_policy("DYNAMIC", tr, venue, compliance=0.75, seed=s)
        mean_reds.append((1.0 - dy_r["Mean Wait (s)"] / st_r["Mean Wait (s)"]) * 100)
        p95_reds.append((1.0 - dy_r["P95 Wait (s)"] / st_r["P95 Wait (s)"]) * 100)
        peak_reds.append((1.0 - dy_r["Peak Queue"] / st_r["Peak Queue"]) * 100)
        effort_deltas.append(dy_r["Mean Effort (w)"] - st_r["Mean Effort (w)"])

    headline = {
        "fans": 18000,
        "seeds": len(seeds),
        "compliance": 0.75,
        "mean_wait_reduction_pct": round(float(np.mean(mean_reds)), 1),
        "mean_wait_reduction_std": round(float(np.std(mean_reds)), 1),
        "p95_wait_reduction_pct": round(float(np.mean(p95_reds)), 1),
        "p95_wait_reduction_std": round(float(np.std(p95_reds)), 1),
        "peak_queue_reduction_pct": round(float(np.mean(peak_reds)), 1),
        "walk_effort_delta_w": round(float(np.mean(effort_deltas)), 2),
    }

    print("\n=== 1. HEADLINE MULTI-SEED BENCHMARK (18,000 FANS, 10 PAIRED SEEDS, p=0.75) ===")
    print(f"Mean wait reduction  : {headline['mean_wait_reduction_pct']:.1f}% ± {headline['mean_wait_reduction_std']:.1f}%  (range {np.min(mean_reds):.1f}%–{np.max(mean_reds):.1f}%)")
    print(f"P95 wait reduction   : {headline['p95_wait_reduction_pct']:.1f}% ± {headline['p95_wait_reduction_std']:.1f}%  (range {np.min(p95_reds):.1f}%–{np.max(p95_reds):.1f}%)")
    print(f"Peak queue reduction : {headline['peak_queue_reduction_pct']:.1f}% ± {np.std(peak_reds):.1f}%")
    print(f"Walk effort delta    : +{headline['walk_effort_delta_w']:.2f} w ± {np.std(effort_deltas):.2f} w")

    # 2. Policy Comparison Table & Per-Gate Equalization Mechanism (seed=42)
    trace_42 = generate_arrival_trace(total_fans=18000, duration_min=120, venue=venue, seed=42)
    r_greedy_42 = run_policy("STATIC_GREEDY", trace_42, venue, seed=42)
    r_fair_42 = run_policy("STATIC_PRINTED", trace_42, venue, seed=42)
    r_dyn_42 = run_policy("DYNAMIC", trace_42, venue, compliance=0.75, seed=42)

    summary_cols = ["Policy", "Mean Wait (s)", "P95 Wait (s)", "Max Wait (s)", "Peak Queue", "Imbalance (CV)", "Mean Effort (w)", "Holds", "Unserved"]
    print("\n=== 2. POLICY COMPARISON TABLE (SEED=42, 18,000 FANS) ===")
    print(pd.DataFrame([r_greedy_42, r_fair_42, r_dyn_42])[summary_cols].to_string(index=False))

    print("\n=== 3. PER-GATE PEAK QUEUE EQUALIZATION MECHANISM (SEED=42, 18,000 FANS) ===")
    n_gates_list = [g for g in venue["gates"] if g["cluster"] == "N"]
    mech_rows = []
    for g in n_gates_list:
        gid = g["gate_id"]
        mech_rows.append({
            "Gate": gid,
            "Cap (/min)": g["lanes"] * g["nominal_rate_per_lane_min"],
            "Printed Assigned": r_fair_42["Gate Assigned"][gid],
            "Printed Peak Q": r_fair_42["Gate Peaks"][gid],
            "Dynamic Assigned": r_dyn_42["Gate Assigned"][gid],
            "Dynamic Peak Q": r_dyn_42["Gate Peaks"][gid],
        })
    print(pd.DataFrame(mech_rows).to_string(index=False))

    # 4. Demand Load Sweep
    print("\n=== 4. DEMAND LOAD SWEEP (FAIR PRINTED-TICKET VS. DYNAMIC, SEED=42) ===")
    sweep_rows = []
    for n_fans in (6000, 12000, 18000, 24000, 30000):
        tr = generate_arrival_trace(total_fans=n_fans, duration_min=120, venue=venue, seed=42)
        st_res = run_policy("STATIC_PRINTED", tr, venue, seed=42)
        dy_res = run_policy("DYNAMIC", tr, venue, compliance=0.75, seed=42)
        red = ((1.0 - dy_res["Mean Wait (s)"] / st_res["Mean Wait (s)"]) * 100) if st_res["Mean Wait (s)"] > 0 else 0.0
        sweep_rows.append({
            "Fans": n_fans,
            "Static Mean (s)": st_res["Mean Wait (s)"],
            "Dynamic Mean (s)": dy_res["Mean Wait (s)"],
            "Wait Reduction": f"{red:.1f}%",
            "Static P95 (s)": st_res["P95 Wait (s)"],
            "Dynamic P95 (s)": dy_res["P95 Wait (s)"],
            "Static CV": st_res["Imbalance (CV)"],
            "Dynamic CV": dy_res["Imbalance (CV)"],
            "Dynamic Holds": dy_res["Holds"],
            "Static Unserved": st_res["Unserved"],
            "Dynamic Unserved": dy_res["Unserved"],
        })
    print(pd.DataFrame(sweep_rows).fillna("n/a").to_string(index=False))
    print("Operational Value Window: 15k–22k fans/cluster. Above ~22k, gates exceed the 600s safety threshold (Holds > 0) and simulation falls back to printed gates.")

    # 5. Compliance Sensitivity Sweep
    print("\n=== 5. FAN COMPLIANCE SENSITIVITY (18,000 FANS, SEED=42) ===")
    comp_rows = []
    for p in (0.30, 0.50, 0.75, 1.00):
        dy_res = run_policy("DYNAMIC", trace_42, venue, compliance=p, seed=42)
        comp_rows.append({
            "Compliance": f"{int(p*100)}%",
            "Mean Wait (s)": dy_res["Mean Wait (s)"],
            "P95 Wait (s)": dy_res["P95 Wait (s)"],
            "Imbalance (CV)": dy_res["Imbalance (CV)"],
            "Actual Effort (w)": dy_res["Mean Effort (w)"],
        })
    print(pd.DataFrame(comp_rows).to_string(index=False))

    # Persist single-source-of-truth benchmark JSON for Dashboard UI
    BENCHMARK_OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(BENCHMARK_OUT, "w", encoding="utf-8") as f:
        json.dump({"headline": headline, "mechanism": mech_rows}, f, indent=2)