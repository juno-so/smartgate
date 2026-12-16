# SmartGate Al Madina: Real-Time IoT and Cloud Crowd-Routing for Stadium Ingress

**Author:** Achraf Boujnane  
**Program:** Cloud & IoT Engineering (1st Year), Institut National des Postes et Télécommunications (INPT), Rabat  
**Target Venue:** Stade Al Madina, Rabat (2030 FIFA World Cup Ingress Abstraction)  

---

## Abstract

Large-scale sporting events frequently suffer from severe localized congestion at perimeter turnstiles even when total stadium entry capacity exceeds spectator arrival demand. Conventional static ticketing assigns spectators rigidly by seating section, ignoring real-time queue dynamics, asymmetric turnstile throughput, and vertical stair-climbing impedance. This report presents **SmartGate Al Madina**, a closed-loop cyber-physical crowd-routing system designed for Stade Al Madina in Rabat. SmartGate combines edge telemetry sensing (ESP32 Hardware Abstraction Layer and virtual sensor fleet), MQTT Quality-of-Service (QoS) 1 ingestion with Exponentially Weighted Moving Average (EWMA) filtering and Little's Law wait estimation, and a probabilistic multi-objective Softmin routing engine governed by strict fail-closed safety invariants. Evaluated across 10 paired stochastic seeds simulating an 18,000-fan surge in Cluster N ($75\%$ fan compliance), SmartGate reduces mean ingress waiting time by **$64.0\% \pm 9.7\%$** and 95th-percentile (P95) tail waiting time by **$74.9\% \pm 5.5\%$** compared to a fair printed-ticket static baseline, while adding only **$+0.84\text{ w} \pm 0.16\text{ w}$** (less than $1\text{ m}$ of equivalent flat walking) in physical travel effort.

---

## 1. Introduction & Operational Problem

During the final 45 minutes prior to kick-off at major football tournaments, spectator arrival rates spike sharply. In traditional stadium operations, each ticket specifies a fixed entry gate determined solely by seating section. While simple to print, static assignment fails under real-world operational asymmetries:

1. **Asymmetric Gate Throughput:** Perimeter gates differ in lane count and turnstile technology (e.g., high-throughput optical speed gates vs. mechanical tripods).
2. **Accessibility Concentration:** Step-free, ground-level gates must absorb $100\%$ of reduced-mobility and wheelchair spectators in addition to their assigned general-admission sections.
3. **Zero Feedback:** Once a queue forms due to a localized surge or a degraded screening lane, static tickets continue funneling newly arriving fans into the bottleneck while adjacent gates remain underutilized.

SmartGate Al Madina addresses this problem by decoupling dynamic wayfinding from static seating sections while preserving hard security, segregation, and accessibility constraints.

---

## 2. System Requirements & Venue Spatial Abstraction

### 2.1 Engineering Requirements
* **Decision Latency:** End-to-end routing queries (`GET /route`) must execute well below a $2.0\text{ s}$ operational budget. Measured across $n = 5,000$ warm invocations via `engine/bench_latency.py`, in-process routing (`route_dynamic()`) executes in sub-millisecond time (mean $\approx 0.04\text{ ms}$, P50 $\approx 0.03\text{ ms}$, P95 $\approx 0.06\text{ ms}$; HTTP adds localhost transport overhead).
* **Safety & Fail-Closed Behavior:** Optimization must never violate zone segregation or route wheelchair users to stairs. Gates with missing, stale ($> 30\text{ s}$), closed, or stalled telemetry must be excluded automatically.
* **Anti-Herding Stability:** Routing recommendations must distribute traffic smoothly rather than oscillating $100\%$ of incoming fans between gates.

### 2.2 Stade Al Madina Zoning Model (`shared/venue_model.json`)
To establish an auditable, single-source-of-truth spatial model grounded in the team's architectural zoning schematic (`docs/the stadium design.html`), Stade Al Madina is modeled as a `team_authored_abstraction`. While the full architectural schematic depicts four perimeter clusters (N, W, E, S), Clusters E and S are out of scope for this prototype; the executable model implements two segregated clusters:

* **Cluster N (`Tribune Nord` — General Public):** Entry `entry_n` feeds three perimeter gates (`gate_n1`, `gate_n2`, `gate_n3`) serving general seating sections `section_101` (lower tier, rows $1\text{--}20$), `section_102` (upper tier, rows $21\text{--}40$), and `section_103` (upper tier, rows $41\text{--}60$).
* **Cluster W (`Tribune Ouest` — VIP & Media):** Entry `entry_w` feeds `gate_w1` (`section_vip_1`, step-free) and `gate_w2` (`section_media_1`, $+4\text{ m}$ climb).

| Gate ID | Cluster | Access Type | Step-Free | Distance $d$ ($\text{m}$) | Climb $h$ ($\text{m}$) | Base Effort $w$ | Row Anchor | Lanes $\times$ Rate ($\text{fans/min}$) |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `gate_n1` | N | Speed Gate | Yes | $65$ | $0$ | $65.0$ | $10$ | $2 \times 42 = 84$ |
| `gate_n2` | N | Tripod | No | $85$ | $9$ | $107.5$ | $30$ | $2 \times 45 = 90$ |
| `gate_n3` | N | Tripod | No | $95$ | $9$ | $117.5$ | $50$ | $2 \times 45 = 90$ |
| `gate_w1` | W | Speed Gate | Yes | $45$ | $0$ | $45.0$ | $8$ | $2 \times 35 = 70$ |
| `gate_w2` | W | Tripod | No | $25$ | $4$ | $35.0$ | $5$ | $1 \times 30 = 30$ |

### 2.3 Biomechanical Effort & Row-Anchor Physics
Climbing stadium stairs imposes substantially higher metabolic effort and slower crowd flow than flat concourse walking. At load time (`load_venue()`), each gate's base effort $w\sb{g}$ is derived dynamically from horizontal distance $d\sb{g}$, vertical elevation gain $h\sb{g}$, and a stair impedance multiplier $k = 2.5$:

$$
w_g = d_g + k \cdot h_g
$$

For a specific spectator ticket $(s, r)$ in section $s$ and seat row $r$, the pair-wise effort $E(s, r, g)$ incorporates an internal tier-transition penalty ($15.0\text{ w}$ if the gate's tier level differs from the section's tier level) and a gate-anchored row proximity term ($\text{slope} = 0.60$):

$$
E(s, r, g) = w_g + \mathbb{I}(\text{level}_g \neq \text{level}_s)\cdot 15.0 + 0.60 \cdot \lvert r - \text{anchor}_g \rvert
$$

Anchoring `gate_n1`, `gate_n2`, and `gate_n3` to rows $10$, $30$, and $50$ respectively ensures that seat row numbers actively steer routing decisions rather than canceling out under shift-invariant normalization.

---

## 3. End-to-End System Architecture

SmartGate is structured as a four-tier closed-loop system orchestrated locally via `./script.sh`:

```text
[Edge Layer: ESP32 HAL / Virtual Fleet]
       │  MQTT JSON (QoS 1, 5s cadence, boot_id/seq dedup)
       ▼
[Broker: Eclipse Mosquitto (localhost:1883)]
       │
       ▼
[Backend: FastAPI + EWMA + Little's Law + SQLite WAL]
       │  GET /state  &  GET /route (?dry_run=true)
       ▼
[Routing Engine: Softmin + Safety Invariants]  ───►  [Control Room UI: Streamlit]
```

### 3.1 Edge Sensing & Hardware Abstraction (`edge/`)
* **Hardware Abstraction Layer (`SensorHAL.h`):** Isolates sensor acquisition behind a compile-time flag (`USE_MOCK_SENSORS`), allowing identical C++ firmware (`main.cpp`) to run in the Wokwi ESP32 simulator or on physical hardware combining a `VL53L0X` Time-of-Flight (ToF) distance sensor and an infrared (IR) turnstile beam-break counter.
* **Physical Range Discipline:** Because a `VL53L0X` optical sensor has an effective range of $\approx 2\text{ m}$, the firmware clamps near-field readings to $200\text{ cm}$ rather than misrepresenting a $2\text{ m}$ measurement as a full multi-meter queue count.
* **Embedded Packet Reliability:** `PubSubClient` defaults to a $256\text{-byte}$ packet buffer, which silently drops $\approx 300\text{-byte}$ JSON payloads. Both `-DMQTT_MAX_PACKET_SIZE=1024` in `platformio.ini` and `client.setBufferSize(1024)` in `main.cpp` are configured, alongside explicit `client.publish()` return checks, NTP clock synchronization, and an MQTT Last Will and Testament (`{"status":"offline"}`).

### 3.2 Stateful Backend & Queue Estimation (`backend/`)
* **QoS-1 Deduplication:** Each edge node generates a random `boot_id` on startup and increments a monotonic `seq` counter. `ingest_core.py` discards duplicate or out-of-order packets where `boot_id == last_boot_id` and $\text{seq} \le \text{seq}\sb{\text{last}}$.
* **EWMA Smoothing & Little's Law:** To suppress short-term arrival bursts without introducing excessive lag, queue occupancy $L$ and service throughput $\lambda$ (clamped to $[0, 120]\text{ fans/min}$) are smoothed with $\alpha = 0.35$:

$$
\hat{L}_t = \alpha L_{\text{raw}} + (1 - \alpha)\hat{L}_{t-1}, \qquad \hat{\lambda}_t = \alpha \lambda_{\text{raw}} + (1 - \alpha)\hat{\lambda}_{t-1}
$$

Expected wait time $\hat{W}_t$ (in seconds) is then computed via Little's Law:

$$
\hat{W}_t = \frac{\hat{L}_t}{\hat{\lambda}_t} \times 60
$$

If $\hat{\lambda}\sb{t} < 1.0\text{ fan/min}$ while $\hat{L}\sb{t} > 0$, the gate is immediately marked `stalled` ($\hat{W}\sb{t} = 9999.0\text{ s}$) and removed from routing eligibility.
* **Concurrency & Preview Isolation (`server.py`):** SQLite operates in Write-Ahead Logging (`PRAGMA journal_mode=WAL;`) mode so the background MQTT ingestion thread and FastAPI endpoints never block each other. The `/route` endpoint supports `?dry_run=true`, allowing the live Streamlit Control Room to poll routing previews every $5\text{ s}$ without injecting phantom assignments into the database.

---

## 4. Dynamic Routing Algorithm & Safety Invariants

### 4.1 Hard Pre-Routing Safety Filters (`engine/router.py`)
Before evaluating any optimization score, `route_dynamic()` enforces five non-negotiable filters:
1. **Cluster & Section Segregation:** Only gates belonging to the ticket's cluster and serving list are considered.
2. **Step-Free Accessibility Guard:** When `accessible=True`, candidate gates must satisfy both `accessible == True` **and** `elevation_gain_m == 0.0` (defense-in-depth against metadata typos).
3. **Operational Status Check:** Gates marked `closed` or `stalled` are excluded.
4. **Fail-Closed Telemetry Freshness:** Gates with `last_seen <= 0` (never reported) or $(t\sb{\text{now}} - t\sb{\text{seen}}) > 30\text{ s}$ are excluded so spectators are never routed blind.
5. **Hard Wait Ceiling:** Gates with $\hat{W}_t \ge 600.0\text{ s}$ ($10\text{ min}$) are excluded. If no safe gate remains, the engine returns `status="hold"` with `alert_ops=True`.

### 4.2 Multi-Objective Softmin Selection
For every eligible candidate gate $i \in \mathcal{G}\sb{\text{elig}}$, three live operational metrics are normalized to $[0, 1]$ via shift-invariant min-max scaling ($\tilde{x}\sb{i}$):

* **Expected Wait Time ($\hat{W}\sb{i}$):** Smoothed Little's Law queue delay in seconds.
* **Pair-Wise Walk Effort ($E\sb{i}$):** Biomechanical walking, stair-climb, and row-anchor impedance.
* **5-Minute Capacity Utilization ($U\sb{i}$):** Recent assignment load ratio defined as:

$$
U_i = \frac{\text{assigned}_{5\text{m},i}}{5 \cdot \text{cap}_i}
$$

The composite gate cost $C\sb{i}$ is computed as:

$$
C_i = 0.50\,\tilde{W}_i + 0.25\,\tilde{E}_i + 0.20\,\tilde{U}_i + 0.05\,P_i
$$

where $P_i = 0.4$ if the gate is `degraded` and $0.0$ otherwise. To prevent deterministic herding oscillations, gate selection probabilities are sampled from a numerically stable (min-shifted) Softmin distribution with temperature $\tau = 0.18$:

$$
P(\text{gate } i) = \frac{\exp\big(-(C_i - C_{\min}) / \tau\big)}{\sum_{j \in \mathcal{G}_{\text{elig}}} \exp\big(-(C_j - C_{\min}) / \tau\big)}
$$

### 4.3 Automated Verification & CI (`engine/test_safety.py`)
Seven automated `pytest` invariants run on every push via GitHub Actions (`.github/workflows/safety.yml`), verifying cluster segregation, step-free wheelchair routing under extreme congestion, defense-in-depth against corrupted elevation flags, fail-safe `HOLD` alerts on gate closure, exclusion of unseen/stale gates, congestion diversion, and within-section row steering. CI also smoke-imports `backend.server` and `edge.virtual_fleet`, re-executes `simulation.py`, and runs `git diff --exit-code docs/benchmark_results.json` to prevent benchmark drift.

---

## 5. Experimental Evaluation & Discussion

### 5.1 Paired Simulation Design (`engine/simulation.py`)
To evaluate SmartGate rigorously without baseline distortion, `simulation.py` compares three policies over a 120-minute pre-kickoff arrival wave (triangular peak at $t = 96\text{ min}$) with a $150\text{-minute}$ drain horizon:
* **`STATIC_GREEDY` (Degenerate Baseline):** Routes every fan to the minimum-$w$ gate (`gate_n1`), illustrating the failure mode of naive distance-only routing.
* **`STATIC_PRINTED` (Fair Baseline):** Routes fans according to printed section assignments (`101→gate_n1`, `102→gate_n2`, `103→gate_n3`), overriding wheelchair tickets to step-free `gate_n1`.
* **`DYNAMIC` (SmartGate):** Routes using live Softmin decisions with a $75\%$ spectator compliance rate ($25\%$ non-compliant fans walk to their printed gate).

Each simulation seed uses three isolated random streams (`rng_route`, `rng_comp`, `rng_serv`) so both policies experience identical $\pm 10\%$ turnstile service-rate fluctuations, and walk effort is recorded for the physical gate *actually traversed* by each fan.

### 5.2 Headline Multi-Seed Results ($18,000$ Fans, $10$ Paired Seeds)
Across 10 independent seeds (`[7, 19, 42, 73, 101, 123, 256, 555, 999, 2026]`) at $18,000$ Cluster N spectators ($75\%$ compliance):

* **Mean Wait Reduction:** **$64.0\% \pm 9.7\%$** (range $45.5\%\text{--}81.8\%$)
* **P95 Tail Wait Reduction:** **$74.9\% \pm 5.5\%$** (range $68.1\%\text{--}86.6\%$)
* **Peak Single-Gate Queue Reduction:** **$73.3\% \pm 4.7\%$**
* **Actual Walk Effort Delta:** **$+0.84\text{ w} \pm 0.16\text{ w}$**

### 5.3 Per-Gate Queue Equalization Mechanism (Seed 42)
Inspecting per-gate assignments and peak queue depths on Seed 42 reveals the exact physical mechanism behind the wait-time reduction:

| Gate | Cap ($\text{fans/min}$) | Printed Assigned | Printed Peak Q | Dynamic Assigned | Dynamic Peak Q |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `gate_n1` | $84$ | $6,614$ | **$391$** | $6,297$ | **$115$** |
| `gate_n2` | $90$ | $5,737$ | $70$ | $5,969$ | **$115$** |
| `gate_n3` | $90$ | $5,649$ | $43$ | $5,734$ | **$115$** |

Because `gate_n1` has lower nominal throughput ($84\text{ vs. }90\text{ fans/min}$) and absorbs all wheelchair tickets, printed-ticket routing creates a $391\text{-person}$ queue on `gate_n1`. SmartGate redirects just $317$ general fans ($\approx 4.8\%$ of `N1` traffic) onto `gate_n2` and `gate_n3`, equalizing peak queues across all three gates at **$115\text{ people}$**.

### 5.4 Demand Load Sweep & Operational Value Window (Seed 42)

| Cluster N Fans | Static Mean ($\text{s}$) | Dynamic Mean ($\text{s}$) | Wait Reduction | Static P95 ($\text{s}$) | Dynamic P95 ($\text{s}$) | Static CV | Dynamic CV | Dynamic Holds |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| $6,000$ | $0.0$ | $0.0$ | $0.0\%$ | $0.0$ | $0.0$ | $\text{n/a}$ | $\text{n/a}$ | $0$ |
| $12,000$ | $0.1$ | $0.1$ | $0.0\%$ | $0.0$ | $0.0$ | $0.690$ | $0.892$ | $0$ |
| **$18,000$** | **$28.6$** | **$11.6$** | **$59.4\%$** | **$230.0$** | **$67.0$** | **$1.260$** | **$0.170$** | **$0$** |
| $24,000$ | $224.8$ | $199.7$ | $11.2\%$ | $1,036.0$ | $603.0$ | $0.749$ | $0.076$ | $1,529$ |
| $30,000$ | $578.5$ | $560.4$ | $3.1\%$ | $1,996.0$ | $1,637.0$ | $0.559$ | $0.087$ | $12,182$ |

This sweep defines SmartGate's **Operational Value Window ($15,000\text{--}22,000\text{ fans/cluster}$)**:
* **Below $14,000$ fans:** Peak arrival rates remain well below Cluster N's $264\text{ fans/min}$ aggregate capacity, so queues do not form under either policy.
* **Between $15,000$ and $22,000$ fans:** Localized bottlenecks develop on `gate_n1` while `gate_n2`/`gate_n3` retain spare capacity, allowing SmartGate to achieve $\approx 60\%\text{--}64\%$ mean wait reduction and reduce queue imbalance CV from $1.260$ to $0.170$ with zero concourse holds.
* **Above $22,000$ fans:** All gates saturate beyond the $600\text{ s}$ safety threshold; SmartGate keeps all three gates tightly balanced ($\text{CV} = 0.076\text{--}0.087$) while triggering protective concourse `HOLD` alerts ($1,529$ holds at $24\text{k}$; $12,182$ holds at $30\text{k}$) because routing redistributes slack but cannot create physical turnstile capacity.

### 5.5 Fan Compliance Sensitivity ($18,000$ Fans, Seed 42)

| Compliance Rate ($p$) | Mean Wait ($\text{s}$) | P95 Wait ($\text{s}$) | Imbalance (CV) | Actual Walk Effort ($\text{w}$) |
| :---: | :---: | :---: | :---: | :---: |
| $30\%$ | $11.2$ | $66.0$ | $0.150$ | $95.36$ |
| $50\%$ | $11.3$ | $66.0$ | $0.146$ | $95.62$ |
| $75\%$ | $11.6$ | $67.0$ | $0.170$ | $95.84$ |
| $100\%$ | $11.8$ | $67.0$ | $0.212$ | $96.01$ |

Because equalizing Cluster N only requires shifting $\approx 5\%$ of `gate_n1` traffic, SmartGate maintains virtually identical wait-time performance even when $70\%$ of spectators ignore dynamic recommendations.

---

## 6. Known Limitations & Future Roadmap

1. **Row-Anchor Span Saturation:** Because gate anchors span rows $10, 30, 50$ while `section_103` extends to row $60$, rows $50\text{--}60$ experience identical relative L1 distance differences after min-max scaling. Extending the upper anchor to row $55\text{--}60$ or using a signed gradient resolves this boundary effect.
2. **Concourse Hold Modeling:** In the load sweep above $22,000$ fans, `HOLD` events fall back to printed-ticket queues for accounting simplicity rather than simulating a dedicated concourse holding buffer.
3. **Hardware & Cloud Deployment:** Future work will flash `edge/firmware` (`USE_MOCK_SENSORS 0`) onto physical ESP32 + VL53L0X + IR turnstile hardware and migrate the local Mosquitto/FastAPI/SQLite stack to AWS IoT Core (X.509 mTLS on port $8883$), AWS Lambda, and Amazon DynamoDB On-Demand.

---

## 7. Conclusion

SmartGate Al Madina demonstrates that combining lightweight near-field IoT telemetry with Little's Law queue estimation and Softmin probabilistic routing substantially improves stadium ingress efficiency without compromising crowd safety. Grounded in a fair printed-ticket baseline and paired stochastic evaluation, SmartGate cuts mean wait times by $64.0\%$ and P95 tail waits by $74.9\%$ for under one unit of additional walking effort, while enforcing seven automated fail-closed safety invariants.