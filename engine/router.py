import math
import random
import time
from dataclasses import dataclass
from baseline import eligible_gates


@dataclass
class RouterConfig:
    alpha_wait: float = 0.50
    beta_walk: float = 0.25
    gamma_load: float = 0.20
    delta_penalty: float = 0.05
    temperature: float = 0.18
    stale_after_s: int = 30
    hard_max_wait_s: float = 1800.0
    level_mismatch_w: float = 15.0
    row_effort_slope: float = 0.60


def _minmax(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return [0.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def _softmin(scores: list[float], temperature: float) -> list[float]:
    t = max(temperature, 1e-3)
    min_s = min(scores)
    weights = [math.exp(-(s - min_s) / t) for s in scores]
    total = sum(weights)
    return [w / total for w in weights]


def _pair_walk_effort(gate: dict, sec_meta: dict, row: int, config: RouterConfig) -> float:
    """Computes effective effort w for a specific (section, row, gate) combination."""
    base_w = float(gate["effective_weight_w"])
    level_pen = config.level_mismatch_w if gate.get("level") != sec_meta.get("level") else 0.0
    r_min, r_max = sec_meta.get("rows", [1, 20])
    mid_row = (r_min + r_max) / 2.0
    anchor = float(gate.get("row_anchor", mid_row))
    row_pen = config.row_effort_slope * abs(row - anchor)
    return round(base_w + level_pen + row_pen, 1)


def route_dynamic(
    ticket: dict,
    venue: dict,
    live_state: dict[str, dict],
    now_ts: int | None = None,
    config: RouterConfig | None = None,
    rng: random.Random | None = None,
) -> dict:
    config = config or RouterConfig()
    rng = rng or random.Random()
    now = int(time.time()) if now_ts is None else now_ts

    cluster_id, sec_meta, matches = eligible_gates(ticket, venue)
    if not cluster_id or not sec_meta:
        return {"status": "error", "reason": f"Unknown section: {ticket.get('section')}"}

    r_min, r_max = sec_meta.get("rows", [1, 100])
    row = int(ticket.get("row", r_min))
    if not (r_min <= row <= r_max):
        return {
            "status": "error",
            "reason": f"Row {row} is outside {ticket['section']} valid range [{r_min}..{r_max}]",
        }

    if not matches:
        return {
            "status": "hold",
            "alert_ops": True,
            "cluster": cluster_id,
            "section": ticket["section"],
            "row": row,
            "reason": "No accessible step-free gate defined in cluster",
        }

    candidates = []
    for g in matches:
        gid = g["gate_id"]
        live = live_state.get(gid)
        if not live:
            continue

        status = live.get("status", "operational")
        if status in ("closed", "stalled"):
            continue

        last_seen = int(live.get("last_seen", 0))
        if last_seen <= 0 or (now - last_seen) > config.stale_after_s:
            continue

        wait_s = float(live.get("estimated_wait_seconds", 0.0))
        if wait_s >= config.hard_max_wait_s:
            continue

        pen = 0.4 if status == "degraded" else 0.0
        pair_w = _pair_walk_effort(g, sec_meta, row, config)
        cap_5m = max(1.0, float(g["lanes"]) * float(g["nominal_rate_per_lane_min"]) * 5.0)
        load_util = float(live.get("assigned_last_5min", 0.0)) / cap_5m

        candidates.append({
            "gate": g,
            "pair_w": pair_w,
            "wait_s": wait_s,
            "load_util": load_util,
            "penalty": pen,
        })

    if not candidates:
        return {
            "status": "hold",
            "alert_ops": True,
            "cluster": cluster_id,
            "section": ticket["section"],
            "row": row,
            "reason": "All eligible gates are closed, stale, or over safety threshold — hold at concourse",
        }

    norm_wait = _minmax([c["wait_s"] for c in candidates])
    norm_walk = _minmax([c["pair_w"] for c in candidates])
    norm_load = _minmax([c["load_util"] for c in candidates])

    costs = [
        config.alpha_wait * norm_wait[i]
        + config.beta_walk * norm_walk[i]
        + config.gamma_load * norm_load[i]
        + config.delta_penalty * candidates[i]["penalty"]
        for i in range(len(candidates))
    ]
    probs = _softmin(costs, config.temperature)

    r_val = rng.random()
    cum = 0.0
    chosen_idx = len(candidates) - 1
    for i, p in enumerate(probs):
        cum += p
        if r_val <= cum:
            chosen_idx = i
            break

    chosen = candidates[chosen_idx]
    g = chosen["gate"]

    return {
        "status": "routed",
        "mode": "dynamic_softmin",
        "cluster": cluster_id,
        "section": ticket["section"],
        "row": row,
        "recommended_gate": g["gate_id"],
        "gate_label": g["label"],
        "walk_effort_w": chosen["pair_w"],
        "walk_note": g["walk_note"],
        "estimated_wait_seconds": round(chosen["wait_s"], 1),
        "selection_probability": round(probs[chosen_idx], 3),
        "valid_until": now + 150,
        "reason": f"Selected {g['gate_id']} (cost={costs[chosen_idx]:.2f}, prob={probs[chosen_idx]:.0%}) balancing wait and effort",
    }