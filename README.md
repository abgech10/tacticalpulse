# TacticalPulse — Football Analytics, Recruitment & Match Simulation Platform

A decoupled, containerized football analytics and management platform built with **Python (Flask), SQLite, Docker Compose, and Databricks**. Managers build a 16-player squad from the FIFA 21 dataset (18,719 players) under a 100.0M budget, compete in 8-club divisions (A–E) with a shared ageing and growing player pool, coach matches live with a calibrated discrete-event simulation engine, and scout undervalued talent through an independent recruitment microservice.

---

## System Architecture

TacticalPulse runs as **two isolated services**, each with its own SQLite database and no cross-service module imports (sharing only `shared/signing.py` for HMAC-SHA256 request signing via an environment-only `TFA_INTERNAL_SECRET`):

```mermaid
flowchart LR
    Browser -->|HTTP| Main[Web App :5000<br/>Flask + football.db<br/>Match Engine, Tactics, Leagues]
    Main -->|Signed HTTP| Rec[Recruitment Service :5001<br/>Flask + recruitment.db<br/>Valuation, Scatter Plot, Shortlists]
    Rec -->|Signed HTTP| Main
    DBX[(Databricks SQL Warehouse<br/>recruitment_scores)] -->|databricks-sql-connector| Rec
```

* **Web App (`main`, port 5000, `football.db`):** Runs the discrete-event match engine, tactical roles, Monte Carlo live-coaching evaluator, divisions (A–E), and shared player pool.
* **Recruitment Service (`recruitment`, port 5001, `recruitment.db`):** Syncs pretrained player valuation scores from **Databricks** (or CSV fallback), computes market-vs-model value gaps, and serves scouting analytics. If unavailable, the web app degrades recruitment gracefully (`503`) while all core features continue operating.

---

## 1. Discrete-Event Match Engine & Calibration Lab

`backend/engine.py` ports a 38-class Java match simulator into Python with two profiles: `calibrated` (default) and `java` (legacy baseline).

### Engine Fixes & Feature Mapping
* **Dynamic Event Selection:** In the original port, attacks, shots, and fouls were bound to a single designated player picked at kickoff—causing teams to stop attacking once that player was substituted. Actors are now selected dynamically per event, weighted by position and rating (restoring minutes 61–90 attacking volume from 39% back to 90% of first-half-hour output).
* **Database-to-Engine Inputs:**
  * **Rating (0–10):** `overall / 10`
  * **Stamina (0–10):** `power_stamina / 10`
  * **Aggression / Injury Prone:** `mentality_aggression > 75` / `'Injury Prone'` in `player_traits`
  * **Role:** Primary (first) position in `player_positions`
  * **League Strength:** Mean `overall / 10` across all clubs in the league

### Coordinate-Descent Calibration (`python -m backend.calibration --search`)
The calibration lab simulates **400 same-league top-5 fixtures** plus **180 top-3 vs. bottom-3 fixtures** (fixed seeds) and tunes `EngineConfig` parameters via coordinate descent against real top-flight football averages, then validates on a held-out fixture set:

| Per-Match Metric | Target | `java` Baseline | `calibrated` |
| :--- | :---: | :---: | :---: |
| Goals | 2.7 | 4.6 | **2.6 – 2.9** |
| Shots on target | 8.5 | 12.2 | **7.9 – 8.9** |
| Fouls | 22.0 | 8.5 | **22.3 – 22.7** |
| Yellow cards | 4.0 | 8.5 | **3.8 – 4.0** |
| Red cards | 0.15 | 4.0 | **0.17 – 0.18** |
| 0–0 draws | 7.5% | 2.0% | **6.0%** |
| Top-3 beats Bottom-3 | ~72% | 41% | **68 – 73%** |
| Top scorer share of team goals | — | 100% | **~76%** |

**Key Parameter Changes:**
* Separated foul (`0.47`) and yellow-card (`0.74`) thresholds (previously both `0.70`, making every foul a booking).
* Lowered straight-red threshold from `1.20` (unreachable above max severity `0.97`) to `0.88`.
* Raised shot-quality cap from `1.0` to `1.5` (with scaled defender terms) so squad quality properly separates top-3 and bottom-3 sides.
* Widened goal randomness from `±0.05` to `±0.45`, distributed goals/assists/fouls across the XI, and reduced foul propensity for already-booked players (~90% reduction).
* *Known limit:* Extreme mismatches (e.g., Barcelona vs. Elche) still yield ~89% home wins vs. ~80% in real markets.

---

## 2. Live Coaching & Monte Carlo Decision Evaluator

Live fixtures pause at key moments (`60'`, `75'`, and immediately after conceding—up to 4 pauses, ≥8 minutes apart). The assistant offers `"Keep as is"`, 3 distinct heuristic-ranked tactical adjustments (covering pressing, line height, full-backs, centre-backs, situational shifts, and bench upgrades), and a manual **"Change a player"** substitution picker (same-line only, enforcing the 5-substitution limit).

### Two-Layer Evaluation (`backend/coaching.py`)
* **Layer 1 (Direct Tactical Effect):** Applied from the pause minute onward; past match state never mutates. Matches are statelessly replayed from `(seed, snapshot, decisions)` to the current pause.
* **Layer 2 (Monte Carlo Decision Quality):** Each candidate option is evaluated by replaying the rest of the match **100 to 300 times** (starting at 100 and adding blocks of 50 while borderline within 2 standard errors). All options share the exact same evaluation seeds derived from `(match_seed, minute, run)` (**common random numbers**), completely independent of the real match's future seed.
* **Objective Function & Noise-Aware Grading:**
  $$\text{Value} = \mathbb{E}[\text{Points}] + 0.15 \times \mathbb{E}[\text{Goal Difference}]$$
  * **Good:** Within `0.10` points of the best option and not significantly worse.
  * **Poor:** Trails the best option by more than `0.30` points plus 1 standard error.
  * **Fair:** Intermediate calls.

**Evaluator Accuracy Benchmark** (45 states: 30 synthetic + 15 real clubs vs. 600-replay reference):

| Metric | Fixed 40 Replays | Adaptive 100–300 Replays |
| :--- | :---: | :---: |
| Verdict agrees with 600-replay reference | 54.0% | **87.8%** (91.7% on real clubs) |
| Good ↔ Poor flips | 6.0% (5/84) | **0.0%** (0/180) |
| Decision latency (median / p95) | — | **1.10 s / 2.75 s** |

### Decision Momentum
A game-mechanic confidence modifier (`±22%` to attacking and defending chances for `12` minutes) triggers **only when the decision mattered**—requiring a `> 0.10` expected-points gap (good call vs. worst offered option, or poor call vs. best offered option).
* Across 110 standard pause states, 35% of good calls clear the `0.10` materiality threshold.
* **Paired-Match Impact (2,000 paired matches, same future seed):**
  * Synthetic squads: `+0.052 pts` per good call, `-0.070 pts` per poor call, **`+7.3` win-rate points** (always-good vs. always-poor coach).
  * Real squads (Everton vs. Leicester): `+0.038 pts` per good call, `-0.044 pts` per poor call, **`+5.5` win-rate points**.

---

## 3. Tactical Roles, Interactions & Balance Lab

### Six-Line Role System (`backend/tactics.py`, `backend/services/attributes.py`)
Roles modify the engine's effect table (`EFFECTS`) and player action weights rather than guaranteeing outcomes:

| Line | Available Roles |
| :--- | :--- |
| **Full-back (LB/RB)** | Overlap, underlap, invert, stay in back three |
| **Centre-back** | Build-up, release medium ball, clear long (+ ball-playing / stopper style) |
| **Midfielder (6/8)** | Zonal or man marking; vertical pass, retain, long ball |
| **Creative Midfielder (10)** | Drift wide, stay central, free roam, join as third midfielder |
| **Winger (LW/RW/LM/RM)** | Dribble, early cross, accurate pass; wide or narrow |
| **Striker (ST)** | Out-and-out 9, false 9 |

* **Attribute-Driven Fit Scaling:** Each player's role score is computed from position-specific attributes (including crossing, vision, composure, agility, marking, finishing) and cut at the **66th and 33rd percentiles** (`Good` = 100% benefit / 50% risk; `OK` = 60% / 100%; `Poor` = 20% / 150%, plus +15% lane breakdown risk on flank roles).
* **Winger Action Weighting:** Action selection scales by $3\times$ for the instructed action, width multiplier (`1.5×` crosses when wide; `1.3×` dribbles/passes and `0.6×` crosses when narrow), and $(\text{role\_score} / 65)^{1.5}$, keeping players anchored to their true skill profile.

### Role Synergies & Collisions (`INTERACTIONS`)

| Role Pair | Type | Engine Effect |
| :--- | :--- | :--- |
| Overlapping FB + Wide Winger (same side) | Collision | Cross success `-12 pts`, `+8%` lane breakdown, `-10%` flank attacks |
| Overlapping FB + Narrow Winger | Synergy | `+10%` flank attacks, `+2%` chances |
| Underlapping FB + Narrow Winger | Synergy | `+0.04` central attack bonus |
| Inverted FB + False 9 | Collision | `+12%` central attacks, `-12%` flank attacks |
| Build-up CBs + Retaining 6/8 | Synergy | `+2` possession, `-6%` central counter risk |

### Balance Lab & Stopper Rebalance (`python -m backend.tactics_lab`)
* **Stopper Rebalance:** On 110 standard test states, Stopper CBs initially dominated as the optimal call in **45.5%** of states (50/110). Reducing resistance (`+6% → +3.5%`), raising foul rate (`+10% → +15%`), adding `+5%` central counter risk, and scoring fit specifically against centre-back stopper traits brought Stopper share down to **17.3%** (19/110)—leaving every tactical option below the 25% dominance cap (top option: Overlapping FB at `18.2%`).
* **Role & Interaction Swings (6,000 matches per setup, 400 seeds × 3 clubs × 5 bot styles, Neutral win rate 31.4%):**
  * Strongest single-role setups: Stopper CBs (`+5.0 pts`), Wingers Dribble (`+4.8 pts`), Wingers Narrow (`+4.6 pts`), CB Clear Long (`+3.8 pts`), 6/8 Man Marking (`+3.6 pts`).
  * **Interaction Isolation (Pair vs. Without Interaction):**
    * Overlapping FB + Wide Winger: `+0.6 pts` vs. `+4.9 pts` without collision (**`-4.3 pts`** collision penalty).
    * Overlapping FB + Narrow Winger: `+6.7 pts` vs. `+4.3 pts` (**`+2.4 pts`** synergy).
    * Underlapping FB + Narrow Winger: **`+12.9 pts`** vs. `+9.0 pts` (**`+3.9 pts`** synergy).

---

## 4. Divisions, Shared Player Pool & Progression

### Calibrated Divisions A–E (`backend/divisions.py`)
Team strength is defined by the mean overall of the **best XI** (`squad_strength()`: best GK + 10 best outfield players). Cut points were calibrated across **681 real bot clubs** (mean `70.10`, SD `5.05`) and **600 sampled 100M user squads** (mean `66.55`, SD `1.05`) on a 0.5 grid enforcing a minimum **≥ 1.5** average gap between adjacent divisions:

| Division | Rating Cut Point | Combined Avg | Bot Avg | Title Points |
| :---: | :---: | :---: | :---: | :---: |
| **A** | ≥ 72.5 | 76.48 | 76.48 | 5 |
| **B** | ≥ 69.0 | 70.65 | 70.65 | 4 |
| **C** | ≥ 67.0 | 67.64 | 67.93 | 3 |
| **D** | ≥ 65.5 | 66.01 | 66.16 | 2 |
| **E** | < 65.5 | 64.10 | 63.42 | 1 |

New 100M squads enter in Divisions C–E and climb to A–B via player development. Bot opponents in each 8-club double round-robin league are drawn from real clubs inside the same division band.

### Shared Player Pool, Growth & Ageing (`backend/pool.py`, `backend/growth.py`)
At each pool season end, **all 18,719 players** (manager squads, bot clubs, and market) advance together once per pool season, with snapshots archived in `pool_history`:
* **Ageing:** Every player ages +1 year from their stored `dob` (anchored to `1 July 2020 + N years`).
* **Rating Progression (clamped 1–99):**
  $$\Delta \text{Overall} = \text{Age Curve} + \text{Performance Bonus} + \text{Division Step}$$
  * *Age Curve:* `≤21: +3.0`, `22–25: +1.0`, `26–29: 0.0`, `30–33: -1.0`, `34–35: -2.0`, `36+: -3.0`
  * *Performance Bonus:* `+0.15` per league goal, `+0.08` per assist (capped at `+2.0`, requires minutes played)
  * *Division Step:* `+0.3` per division above E
* **Retirement (Squad-Level):** Players aged 36+ face a seeded retirement probability (`15%` at 36, `+10%` per additional year); retiring players refund their purchase price to the manager's budget.
* **Player Pricing (`backend/services/pricing.py`):** 4.0M–14.0M fantasy price weighted 70% current rating and 30% log-scaled market value.
* *Long-run note:* Without a youth-intake generator, the pool ages monotonically over 15+ seasons (mean overall drifts `65.6 → 48.8`); youth regeneration is planned as a future extension.

---

## 5. Databricks Recruitment & Valuation Analytics

The standalone `recruitment` service reads versioned outputs from a pretrained player valuation model stored in a Databricks SQL Warehouse (`recruitment_scores`) without ever training or running ML inference inside the web server.

* **Atomic Sync & Data Validation (`recruitment/sync.py`):**
  * Fetches the latest `(scored_at, model_version)` using parameterized SQL (`WHERE model_version = ?`, `use_cloud_fetch=False`, batched `fetchmany` with thread deadlines).
  * Skips clubless rows with no app player, flags `market_value <= 0` as `"no market price"` (unranked), and **rejects** the entire sync if any column is missing, `sofifa_id` duplicates exist, any matched player has a non-finite/non-positive model value, or matched coverage falls below **90%**.
  * Validated versions replace the local SQLite tables in a single atomic transaction with compare-and-swap job tracking.
* **Gap Analysis & Error Bands (`recruitment/service.py`):**
  * Computes market-vs-model value gap (`%`) and stores the **median** and **80th percentile** of $\vert{}\text{gap}\vert{}$ as the version's typical model error band (`y = x(1 ± e)`).
* **Interactive SVG Scatter Plot & Scouting Cards:**
  * Plain-SVG log-log plot (`market_value` vs. `model_value`) with deterministic hash-based sampling above **3,000 points** (always preserving the current page and coach shortlist) and dual color + shape encoding per cluster.
  * Player cards surface up to **5 similar players** (same cluster & role, age within ±2 years, ordered by closest overall), run live `can_sign()` squad-fit validation against the web app, and support persistent coach shortlists with notes.

---

## Quick Start

### Docker Compose (Recommended)

From the `tfa_website` directory:

```bash
# macOS / Linux
export TFA_INTERNAL_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
docker compose up --build
```

```powershell
# Windows PowerShell
$env:TFA_INTERNAL_SECRET = python -c "import secrets; print(secrets.token_hex(32))"
docker compose up --build
```

Open **http://127.0.0.1:5000**. First startup seeds `football.db` from `dataset/dataset/players_21.csv` inside a named Docker volume (`main-data`). Use `docker compose down` (without `-v`) to preserve accounts and shortlists.

### Optional Databricks or Offline CSV Sync

Export these variables in the same terminal before `docker compose up` (passed only to the `recruitment` container):

```bash
export DATABRICKS_HOST="dbc-xxxx.cloud.databricks.com"
export DATABRICKS_HTTP_PATH="/sql/1.0/warehouses/xxxx"
export DATABRICKS_TOKEN="your-read-only-token"
export RECRUITMENT_TABLE="recruitment_scores"
```

To run completely offline with synthetic valuation scores (18,944 rows):

```bash
python -m recruitment.fixture
python -m recruitment.sync_cli --from-file dataset/recruitment_scores_FIXTURE.csv
```

---

## Project Structure & Testing

```text
tfa_website/
├── run.py, Dockerfile, docker-compose.yml
├── shared/signing.py              # HMAC-SHA256 inter-service signing
├── backend/
│   ├── engine.py                  # Discrete-event match engine (calibrated + java)
│   ├── calibration.py             # Coordinate-descent engine calibration lab
│   ├── coaching.py                # Adaptive Monte Carlo live decision evaluator
│   ├── tactics.py, tactics_lab.py # 6-line tactical roles, interactions & balance lab
│   ├── divisions.py               # Divisions A–E cut points & bot matching
│   ├── pool.py, growth.py         # Shared player pool ageing, growth & retirement
│   ├── standings_engine.py        # Ranking & tie-breaker engine
│   ├── scheduler.py               # Canonical round-robin fixture generator
│   ├── main.py, gateway.py, api_user.py, api_internal.py
│   ├── db/                        # SQLite schema, migrations & CSV seeding
│   └── services/                  # Squad, lineup, league, match, analysis, auth
├── recruitment/
│   ├── app.py, api.py             # Standalone recruitment service (:5001)
│   ├── sync.py, source.py         # Databricks / CSV connectors & atomic validation
│   ├── service.py, store.py       # Filtering, scatter sampling, cards & shortlists
│   ├── sync_cli.py, fixture.py    # CLI sync & synthetic score generator
│   └── tests/                     # 13 isolated recruitment service tests
├── frontend/                      # HTML, vanilla JS, CSS
└── tests/                         # 319 engine, concurrency, migration & API tests
```

Run the full **332-test** suite:

```bash
python -m unittest discover -s tests -t .              # 319 web app & engine tests
python -m unittest discover -s recruitment/tests -t .  # 13 recruitment service tests
```
