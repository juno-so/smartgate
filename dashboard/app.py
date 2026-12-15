import json
import sys
import time
from pathlib import Path
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "engine"))

from baseline import load_venue, resolve_section, route_static
from router import route_dynamic

API_BASE_URL = "http://127.0.0.1:8000"
BENCHMARK_JSON = ROOT / "docs" / "benchmark_results.json"

st.set_page_config(page_title="SmartGate Al Madina — Control Room", layout="wide")
venue = load_venue(ROOT / "shared" / "venue_model.json")

st.title("SmartGate Al Madina — Live Crowd Routing Control")
st.caption("Venue model: Team-authored zoning abstraction (Stade Al Madina, Rabat) | Cluster N Deep Focus + Cluster W Contrast")

# --- Sidebar Controls ---
st.sidebar.header("Control Room Settings")
data_source = st.sidebar.radio("Telemetry Source", ["Live API (localhost:8000)", "Offline Fallback Sliders"], index=0)
routing_mode = st.sidebar.radio("Routing Engine Mode", ["DYNAMIC (SmartGate)", "STATIC (Printed Ticket)"], index=0)
auto_refresh = st.sidebar.checkbox("Live Auto-Refresh (every 5s)", value=True)

if st.sidebar.button("Refresh Now"):
    st.rerun()

now_ts = int(time.time())
live_gates = {}
alerts = []
backend_ok = False

if data_source.startswith("Live API"):
    try:
        resp = requests.get(f"{API_BASE_URL}/state", timeout=2)
        resp.raise_for_status()
        state_data = resp.json()
        alerts = state_data.get("alerts", [])
        for g in state_data["gates"]:
            live_gates[g["gate_id"]] = g
        backend_ok = True
        st.sidebar.success("Connected to FastAPI backend")
    except Exception as exc:
        st.sidebar.warning(f"API unreachable — using offline sliders ({exc})")

if not backend_ok:
    n1_q = st.sidebar.slider("Gate N1 Queue (people)", 0, 150, 80)
    n2_q = st.sidebar.slider("Gate N2 Queue (people)", 0, 150, 15)
    n3_q = st.sidebar.slider("Gate N3 Queue (people)", 0, 150, 22)
    n1_st = st.sidebar.selectbox("Gate N1 Status", ["operational", "degraded", "closed"], index=0)
    live_gates = {
        "gate_n1": {"status": n1_st, "estimated_wait_seconds": round((n1_q / 84) * 60, 1), "queue_people_est": n1_q, "service_rate_per_min": 84, "assigned_last_5min": 35, "last_seen": now_ts},
        "gate_n2": {"status": "operational", "estimated_wait_seconds": round((n2_q / 90) * 60, 1), "queue_people_est": n2_q, "service_rate_per_min": 90, "assigned_last_5min": 12, "last_seen": now_ts},
        "gate_n3": {"status": "operational", "estimated_wait_seconds": round((n3_q / 90) * 60, 1), "queue_people_est": n3_q, "service_rate_per_min": 90, "assigned_last_5min": 18, "last_seen": now_ts},
        "gate_w1": {"status": "operational", "estimated_wait_seconds": 10.0, "queue_people_est": 6, "service_rate_per_min": 70, "assigned_last_5min": 5, "last_seen": now_ts},
        "gate_w2": {"status": "operational", "estimated_wait_seconds": 18.0, "queue_people_est": 9, "service_rate_per_min": 30, "assigned_last_5min": 4, "last_seen": now_ts},
    }

# --- Top KPIs ---
n_waits = [float(live_gates[g].get("estimated_wait_seconds", 0)) for g in ("gate_n1", "gate_n2", "gate_n3") if g in live_gates]
mean_wait = sum(n_waits) / len(n_waits) if n_waits else 0.0
std_wait = (sum((w - mean_wait) ** 2 for w in n_waits) / len(n_waits)) ** 0.5 if n_waits else 0.0
cv_imbalance = (std_wait / mean_wait) if mean_wait > 0 else 0.0

k1, k2, k3, k4 = st.columns(4)
k1.metric("Cluster N Mean Wait", f"{mean_wait:.0f} s")
k2.metric("Peak Gate Wait", f"{max(n_waits, default=0):.0f} s")
k3.metric("Load Imbalance (CV)", f"{cv_imbalance:.2f}", help="Coefficient of Variation across Cluster N gates; lower = better balanced")
k4.metric("Active Mode", routing_mode.split()[0])

for a in alerts:
    st.warning(f"**ALERT ({a['gate_id']}):** {a['message']}")

st.divider()

# --- Main Split: Ops State + Chart vs Fan Ticket Routing ---
col_ops, col_fan = st.columns([3, 2])

with col_ops:
    st.subheader("Cluster N & W Live Gate State")
    rows = []
    for g in venue["gates"]:
        lg = live_gates.get(g["gate_id"], {})
        last_seen = int(lg.get("last_seen", 0))
        age = (now_ts - last_seen) if last_seen > 0 else None
        rows.append({
            "Gate": g["gate_id"],
            "Cluster": g["cluster"],
            "Base w": g["effective_weight_w"],
            "Accessible": "Yes (0m)" if g["accessible"] else f"No (+{g['elevation_gain_m']}m)",
            "Queue": lg.get("queue_people_est", 0),
            "Rate (/min)": lg.get("service_rate_per_min", 0),
            "Wait (s)": lg.get("estimated_wait_seconds", 0),
            "Assigned 5m": lg.get("assigned_last_5min", 0),
            "Status": lg.get("status", "unknown"),
            "Age (s)": age if age is not None else "—",
        })
    df_gates = pd.DataFrame(rows)
    st.dataframe(df_gates, use_container_width=True, hide_index=True)

    st.subheader("Live Wait Time Comparison (Seconds)")
    chart_df = df_gates[df_gates["Cluster"] == "N"][["Gate", "Wait (s)", "Queue"]].set_index("Gate")
    st.bar_chart(chart_df)

with col_fan:
    st.subheader("Fan Ticket Routing Preview")
    sec = st.selectbox("Ticket Section", ["section_101", "section_102", "section_103", "section_vip_1", "section_media_1"])
    _, sec_meta = resolve_section(sec, venue)
    r_min, r_max = sec_meta["rows"]
    row_num = st.number_input("Seat Row", min_value=r_min, max_value=r_max, value=(r_min + r_max) // 2)
    acc = st.checkbox("Reduced Mobility / Wheelchair (Step-Free Required)", value=False)
    ticket = {"section": sec, "row": int(row_num), "accessible": acc}

    issue_real = st.button("Issue Ticket (Record Assignment)")

    if routing_mode.startswith("DYNAMIC"):
        if backend_ok:
            r = requests.get(
                f"{API_BASE_URL}/route",
                params={"section": sec, "row": int(row_num), "accessible": str(acc).lower(), "dry_run": str(not issue_real).lower()},
                timeout=2,
            )
            res = r.json()
        else:
            res = route_dynamic(ticket, venue, live_gates, now_ts=now_ts)
    else:
        res = route_static(ticket, venue)

    if res.get("status") == "routed":
        st.success(f"**Use {res['gate_label']}**")
        st.write(f"**Pair Walk Effort:** `{res['walk_effort_w']} w` — {res.get('walk_note', '')}")
        if "estimated_wait_seconds" in res:
            st.write(f"**Estimated Wait:** `{res['estimated_wait_seconds']} s`")
        if "selection_probability" in res:
            st.write(f"**Softmin Selection Prob:** `{res['selection_probability']:.1%}`")
        st.caption(f"Reason: {res['reason']}")
    else:
        st.error(f"**HOLD:** {res.get('reason', 'unknown error')}")

    with st.expander("How It Works: 18,000-Fan Benchmark Mechanism", expanded=True):
        if BENCHMARK_JSON.exists():
            bdata = json.loads(BENCHMARK_JSON.read_text(encoding="utf-8"))
            hl = bdata["headline"]
            st.caption(
                f"{hl['seeds']}-seed paired simulation (Cluster N, {int(hl['compliance']*100)}% compliance): "
                f"Mean wait -{hl['mean_wait_reduction_pct']}% ± {hl['mean_wait_reduction_std']}% | "
                f"P95 wait -{hl['p95_wait_reduction_pct']}% ± {hl['p95_wait_reduction_std']}% | "
                f"Walk delta +{hl['walk_effort_delta_w']} w"
            )
            st.dataframe(pd.DataFrame(bdata["mechanism"]), use_container_width=True, hide_index=True)
        else:
            st.info("Run `python engine/simulation.py` once to populate live benchmark metrics.")

with st.expander("Zoning & Segregation Schematic (docs/the stadium design.html)", expanded=True):
    html_file = ROOT / "docs" / "the stadium design.html"
    if html_file.exists():
        components.html(html_file.read_text(encoding="utf-8"), height=620, scrolling=True)

if auto_refresh and backend_ok:
    time.sleep(5)
    st.rerun()