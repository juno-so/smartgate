import math
import random
import time
from dataclasses import dataclass


@dataclass
class RouterConfig:
    alpha: float = 0.50          # Weight for live queue wait time
    beta: float = 0.25           # Weight for physical walking effort (w = d + 2.5h)
    gamma: float = 0.20          # Weight for forward-looking en-route load (anti-herding)
    delta: float = 0.05          # Weight for degraded status / stale telemetry penalty
    temperature: float = 0.25    # Softmin temperature (lower = greedier, higher = smoother split)
    commit_window_s: int = 150   # Recommendation validity window (seconds)
    hard_max_wait_s: float = 1800.0
    stale_after_s: int = 30


def _minmax(val: float, series: list[float]) -> float:
    """Normalizes a value into [0.0, 1.0] across the eligible gate set."""
    lo, hi = min(series), max(series)
    if math.isclose(hi, lo):
        return 0.0
    return (val - lo) / (hi - lo)


def _softmin(scores: dict[str, float], temperature: float) -> dict[str, float]:
    """Converts cost scores into selection probabilities (lower cost -> higher probability)."""
    t = max(temperature, 1e-3)
    min_s = min(scores.values())  # Shift by min score to prevent math.exp overflow
    exps = {gid: math.exp(-(s - min_s) / t) for gid, s in scores.items()}
    total = sum(exps.values())
    return {gid: val / total for gid, val in exps.items()}


def route_dynamic(
    ticket: dict,
    venue: dict,
    live_gates: dict[str, dict],
    now_ts: int | None = None,
    config: RouterConfig = RouterConfig(),
    rng: random.Random | None = None,
) -> dict:
    now = now_ts or int(time.time())
    rng = rng or random.Random()

    section_id = ticket.get("section")
    section_meta = next((s for s in venue["sections"] if s["section_id"] == section_id), None)
    if not section_meta:
        return {"status": "error", "reason": f"unknown_section: {section_id}"}

    cluster = section_meta["cluster"]
    accessible_req = bool(ticket.get("accessible", False))

    # =========================================================================
    # STAGE 1: Hard Safety, Segregation & Accessibility Filters (Non-Negotiable)
    # =========================================================================
    eligible = []
    for g in venue["gates"]:
        if g["cluster"] != cluster:
            continue
        if section_id not in g["serves"]:
            continue
        if accessible_req and (not g["accessible"] or g["elevation_gain_m"] > 0):
            continue

        live = live_gates.get(g["gate_id"], {})
        status = live.get("status", "operational")
        wait_s = float(live.get("estimated_wait_seconds", 0.0))

        if status not in ("operational", "degraded"):
            continue
        if wait_s >= config.hard_max_wait_s:
            continue

        eligible.append((g, live))

    # Fail safe, never fail open
    if not eligible:
        return {
            "status": "hold",
            "reason": "no_safe_eligible_gate — steward assistance required",
            "alert_ops": True,
        }

    # =========================================================================
    # STAGE 2: Multi-Objective Soft Cost Score
    # =========================================================================
    waits = [float(live.get("estimated_wait_seconds", 0.0)) for _, live in eligible]
    efforts = [float(g["effective_weight_w"]) for g, _ in eligible]
    loads = []
    penalties = []

    for g, live in eligible:
        cap_5min = max(1.0, float(g["lanes"]) * float(g["nominal_rate_per_lane_min"]) * 5.0)
        assigned_5m = float(live.get("assigned_last_5min", 0.0))
        loads.append(assigned_5m / cap_5min)

        pen = 0.0
        if live.get("status") == "degraded":
            pen += 0.5
        last_seen = int(live.get("last_seen", now))
        if last_seen > 0 and (now - last_seen) > config.stale_after_s:
            pen += 0.5
        penalties.append(min(1.0, pen))

    scores = {}
    for (g, _), w, e, l, p in zip(eligible, waits, efforts, loads, penalties):
        scores[g["gate_id"]] = (
            config.alpha * _minmax(w, waits)
            + config.beta * _minmax(e, efforts)
            + config.gamma * _minmax(l, loads)
            + config.delta * p
        )

    # =========================================================================
    # STAGE 3: Softmin Probabilistic Assignment (Anti-Herding)
    # =========================================================================
    probs = _softmin(scores, config.temperature)
    gate_ids = list(probs.keys())
    weights = [probs[gid] for gid in gate_ids]
    chosen_id = rng.choices(gate_ids, weights=weights, k=1)[0]

    chosen_static, chosen_live = next(item for item in eligible if item[0]["gate_id"] == chosen_id)
    ranked = sorted(eligible, key=lambda item: scores[item[0]["gate_id"]])

    walk_note = (
        "Step-free lower level access"
        if chosen_static["elevation_gain_m"] == 0
        else f"Upper tier — +{chosen_static['elevation_gain_m']} m climb"
    )
    is_fresh = (now - int(chosen_live.get("last_seen", now))) <= config.stale_after_s

    return {
        "status": "routed",
        "ticket": {"section": section_id, "row": ticket.get("row"), "accessible": accessible_req},
        "recommended_gate": chosen_id,
        "gate_label": chosen_static["label"],
        "estimated_wait_seconds": round(float(chosen_live.get("estimated_wait_seconds", 0.0)), 1),
        "walk_effort_w": chosen_static["effective_weight_w"],
        "walk_note": walk_note,
        "alternatives": [
            {
                "gate_id": g["gate_id"],
                "estimated_wait_seconds": round(float(l.get("estimated_wait_seconds", 0.0)), 1),
            }
            for g, l in ranked if g["gate_id"] != chosen_id
        ],
        "reason": f"Selected {chosen_id} (cost={scores[chosen_id]:.2f}, prob={probs[chosen_id]:.0%}) balancing wait and effort",
        "valid_until": now + config.commit_window_s,
        "confidence": 0.90 if is_fresh else 0.55,
    }