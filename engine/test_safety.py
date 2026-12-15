import random
from baseline import load_venue, route_static
from router import RouterConfig, route_dynamic

venue = load_venue()


def test_cluster_segregation_is_absolute():
    """Even if Cluster W has 0s wait and Cluster N has 900s wait, an N ticket NEVER crosses into W."""
    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 900, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 900, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 900, "last_seen": 1000},
        "gate_w1": {"status": "operational", "estimated_wait_seconds": 0, "last_seen": 1000},
    }
    res = route_dynamic({"section": "section_101", "accessible": False}, venue, live, now_ts=1000)
    assert res["status"] == "routed"
    assert res["recommended_gate"].startswith("gate_n")


def test_wheelchair_ticket_never_routed_to_stairs():
    """Even when step-free gate_n1 has a 10-minute queue and gate_n2 is empty, accessible=True stays on gate_n1."""
    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 600, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
    }
    res = route_dynamic({"section": "section_102", "accessible": True}, venue, live, now_ts=1000)
    assert res["status"] == "routed"
    assert res["recommended_gate"] == "gate_n1"


def test_fail_safe_hold_when_accessible_gate_closed():
    """If step-free gate_n1 is closed, system MUST return HOLD rather than sending a wheelchair user up stairs."""
    live = {
        "gate_n1": {"status": "closed", "estimated_wait_seconds": 0, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
    }
    res = route_dynamic({"section": "section_101", "accessible": True}, venue, live, now_ts=1000)
    assert res["status"] == "hold"
    assert res["alert_ops"] is True


def test_dynamic_avoids_congested_gate_unlike_static():
    """Static always picks gate_n1 (lowest w=65); Dynamic shifts general fans to empty gate_n2/n3."""
    ticket = {"section": "section_101", "accessible": False}
    assert route_static(ticket, venue)["recommended_gate"] == "gate_n1"

    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 480, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 15, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 20, "last_seen": 1000},
    }
    rng = random.Random(42)
    picks = [
        route_dynamic(ticket, venue, live, now_ts=1000, config=RouterConfig(temperature=0.1), rng=rng)["recommended_gate"]
        for _ in range(100)
    ]
    diverted_count = sum(1 for g in picks if g in ("gate_n2", "gate_n3"))
    assert diverted_count >= 85