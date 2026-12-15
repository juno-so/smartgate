import json
from pathlib import Path

DEFAULT_VENUE_PATH = Path(__file__).resolve().parent.parent / "shared" / "venue_model.json"


def load_venue(path: Path | str = DEFAULT_VENUE_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        venue = json.load(f)

    k = float(venue.get("stair_impedance_multiplier", 2.5))
    for g in venue.get("gates", []):
        g["effective_weight_w"] = round(float(g["distance_m"]) + k * float(g["elevation_gain_m"]), 2)
    return venue


def resolve_section(section_id: str, venue: dict) -> tuple[str, dict] | None:
    for cluster_id, cdata in venue["clusters"].items():
        if section_id in cdata["sections"]:
            return cluster_id, cdata["sections"][section_id]
    return None


def eligible_gates(ticket: dict, venue: dict) -> tuple[str | None, dict | None, list[dict]]:
    sec_info = resolve_section(ticket["section"], venue)
    if not sec_info:
        return None, None, []
    cluster_id, sec_meta = sec_info
    require_acc = bool(ticket.get("accessible", False))

    matches = [
        g for g in venue["gates"]
        if g["cluster"] == cluster_id
        and ticket["section"] in g["serves"]
        and (not require_acc or (g["accessible"] and float(g.get("elevation_gain_m", 0)) == 0.0))
    ]
    return cluster_id, sec_meta, matches


def route_static(ticket: dict, venue: dict) -> dict:
    """Fair static baseline: printed section-to-gate assignment (with step-free override)."""
    cluster_id, sec_meta, matches = eligible_gates(ticket, venue)
    if not cluster_id or not sec_meta:
        return {"status": "error", "reason": f"Unknown section: {ticket.get('section')}"}
    if not matches:
        return {"status": "hold", "alert_ops": True, "reason": "No accessible gate available in cluster"}

    default_gid = sec_meta.get("default_gate")
    chosen = next((g for g in matches if g["gate_id"] == default_gid), None)
    if chosen is None:
        chosen = min(matches, key=lambda g: g["effective_weight_w"])

    return {
        "status": "routed",
        "mode": "static_printed_ticket",
        "cluster": cluster_id,
        "section": ticket["section"],
        "row": ticket.get("row", 1),
        "recommended_gate": chosen["gate_id"],
        "gate_label": chosen["label"],
        "walk_effort_w": chosen["effective_weight_w"],
        "walk_note": chosen["walk_note"],
        "reason": f"Static printed-ticket gate for {ticket['section']}",
    }


def route_static_greedy(ticket: dict, venue: dict) -> dict:
    """Degenerate static baseline: picks lowest static effort w regardless of section."""
    cluster_id, sec_meta, matches = eligible_gates(ticket, venue)
    if not cluster_id or not sec_meta:
        return {"status": "error", "reason": f"Unknown section: {ticket.get('section')}"}
    if not matches:
        return {"status": "hold", "alert_ops": True, "reason": "No accessible gate available in cluster"}

    chosen = min(matches, key=lambda g: g["effective_weight_w"])
    return {
        "status": "routed",
        "mode": "static_greedy_nearest",
        "cluster": cluster_id,
        "section": ticket["section"],
        "row": ticket.get("row", 1),
        "recommended_gate": chosen["gate_id"],
        "gate_label": chosen["label"],
        "walk_effort_w": chosen["effective_weight_w"],
        "walk_note": chosen["walk_note"],
        "reason": "Greedy minimum static walk effort w",
    }