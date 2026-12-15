import copy
import random
from baseline import load_venue, route_static
from router import RouterConfig, route_dynamic

venue = load_venue()


def test_cluster_segregation_is_absolute():
    """Cluster N tickets can never route to Cluster W gates, and vice versa."""
    live = {
        g["gate_id"]: {"status": "operational", "estimated_wait_seconds": 10, "last_seen": 1000}
        for g in venue["gates"]
    }
    res_n = route_dynamic({"section": "section_101", "row": 10, "accessible": False}, venue, live, now_ts=1000)
    assert res_n["recommended_gate"] in ("gate_n1", "gate_n2", "gate_n3")

    res_vip = route_dynamic({"section": "section_vip_1", "row": 5, "accessible": False}, venue, live, now_ts=1000)
    assert res_vip["recommended_gate"] == "gate_w1"


def test_wheelchair_ticket_never_routed_to_stairs():
    """Even when gate_n1 has a 15-min wait and n2/n3 are empty, wheelchair fans only get step-free gate_n1."""
    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 500, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
    }
    for _ in range(30):
        res = route_dynamic({"section": "section_102", "row": 25, "accessible": True}, venue, live, now_ts=1000)
        assert res["status"] == "routed"
        assert res["recommended_gate"] == "gate_n1"


def test_wheelchair_defense_in_depth_against_bad_elevation_data():
    """Even if a gate is mislabelled accessible=True with elevation_gain_m > 0, it is rejected."""
    corrupted = copy.deepcopy(venue)
    for g in corrupted["gates"]:
        if g["gate_id"] == "gate_n2":
            g["accessible"] = True  # Misconfigured flag while elevation_gain_m remains 9

    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 400, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
    }
    for _ in range(30):
        res = route_dynamic({"section": "section_102", "row": 25, "accessible": True}, corrupted, live, now_ts=1000)
        assert res["recommended_gate"] == "gate_n1"


def test_fail_safe_hold_when_accessible_gate_closed():
    """If step-free gate_n1 closes, wheelchair fans get HOLD with alert_ops — never directed to stairs."""
    live = {
        "gate_n1": {"status": "closed", "estimated_wait_seconds": 0, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 1000},
    }
    res = route_dynamic({"section": "section_101", "row": 5, "accessible": True}, venue, live, now_ts=1000)
    assert res["status"] == "hold"
    assert res["alert_ops"] is True


def test_dynamic_avoids_congested_gate_unlike_static():
    """Static picks printed gate_n1 for section_101; Dynamic shifts general fans to empty gate_n2/n3."""
    ticket = {"section": "section_101", "row": 10, "accessible": False}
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
    assert sum(1 for g in picks if g in ("gate_n2", "gate_n3")) >= 85


def test_unseen_or_stale_gate_excluded():
    """A gate with never-seen (last_seen=0) or stale telemetry is excluded, never routed blind."""
    ticket = {"section": "section_102", "row": 25, "accessible": False}
    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 60, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 0, "last_seen": 0},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 5, "last_seen": 900},
    }
    for _ in range(25):
        res = route_dynamic(ticket, venue, live, now_ts=1000)
        assert res["recommended_gate"] == "gate_n1"


def test_row_anchor_steers_gate_selection():
    """Both within-section (row 41 vs 49 in section_103) and across-section rows shift gate_n3 share."""
    live = {
        "gate_n1": {"status": "operational", "estimated_wait_seconds": 120, "last_seen": 1000},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": 120, "last_seen": 1000},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": 120, "last_seen": 1000},
    }
    # 1. Pure within-section isolation (identical section_103 level penalty)
    sec103_front = [
        route_dynamic({"section": "section_103", "row": 41, "accessible": False}, venue, live, now_ts=1000, rng=random.Random(i))["recommended_gate"]
        for i in range(400)
    ]
    sec103_back = [
        route_dynamic({"section": "section_103", "row": 49, "accessible": False}, venue, live, now_ts=1000, rng=random.Random(i))["recommended_gate"]
        for i in range(400)
    ]
    assert sec103_back.count("gate_n3") > sec103_front.count("gate_n3")

    # 2. Full stadium front-to-back contrast
    stadium_front = [
        route_dynamic({"section": "section_101", "row": 1, "accessible": False}, venue, live, now_ts=1000, rng=random.Random(i))["recommended_gate"]
        for i in range(200)
    ]
    stadium_back = [
        route_dynamic({"section": "section_103", "row": 60, "accessible": False}, venue, live, now_ts=1000, rng=random.Random(i))["recommended_gate"]
        for i in range(200)
    ]
    assert stadium_back.count("gate_n3") > stadium_front.count("gate_n3")