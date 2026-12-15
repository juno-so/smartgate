import json
from pathlib import Path

DEFAULT_VENUE_PATH = Path(__file__).resolve().parent.parent / "shared" / "venue_model.json"


def load_venue(path: Path = DEFAULT_VENUE_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def route_static(ticket: dict, venue: dict) -> dict:
    """Control baseline: picks the eligible gate with lowest static effort w, blind to live queues."""
    section_id = ticket.get("section")
    section_meta = next((s for s in venue["sections"] if s["section_id"] == section_id), None)
    if not section_meta:
        return {"status": "error", "reason": f"unknown_section: {section_id}"}

    cluster = section_meta["cluster"]
    accessible_req = bool(ticket.get("accessible", False))

    eligible = [
        g for g in venue["gates"]
        if g["cluster"] == cluster
        and section_id in g["serves"]
        and (not accessible_req or (g["accessible"] and g["elevation_gain_m"] == 0))
    ]

    if not eligible:
        return {
            "status": "hold",
            "reason": "no_safe_eligible_gate — steward assistance required",
            "alert_ops": True,
        }

    chosen = min(eligible, key=lambda g: g["effective_weight_w"])
    walk_note = (
        "Step-free lower level access"
        if chosen["elevation_gain_m"] == 0
        else f"Upper tier — +{chosen['elevation_gain_m']} m climb"
    )

    return {
        "status": "routed",
        "ticket": {"section": section_id, "row": ticket.get("row"), "accessible": accessible_req},
        "recommended_gate": chosen["gate_id"],
        "gate_label": chosen["label"],
        "walk_effort_w": chosen["effective_weight_w"],
        "walk_note": walk_note,
        "reason": "Static baseline: lowest walking effort w (ignores live queue)",
    }