"""
Calibration lab for the match engine.

    python -m backend.calibration                 # compare the java and calibrated profiles with the targets
    python -m backend.calibration --search        # re-tune the calibrated constants (takes a few minutes)

Method
  1. Build a fixed set of fixtures: random pairs of clubs from the same league, taken
     from the five biggest European leagues in the database, random formations and referees.
  2. Play every fixture with fixed seeds, so two parameter sets are compared on exactly the
     same random numbers (common random numbers: less noise when comparing).
  3. Average the match statistics and compare them with approximate real top-league averages.
  4. --search runs coordinate descent: one constant at a time is nudged up or down and the
     change is kept only if the error against the targets gets smaller.
"""
from __future__ import annotations

import argparse
import random
import statistics
from dataclasses import replace
from typing import Dict, List, Tuple

from backend import config as app_config
from backend.db.database import connect
from backend.engine import CALIBRATED, JAVA, EngineConfig, simulate_match
from backend.services.match_service import MatchService

LEAGUES = ["English Premier League", "Spain Primera Division", "German 1. Bundesliga",
           "Italian Serie A", "French Ligue 1"]

# Approximate per-match averages (both teams) in recent top European league seasons.
TARGETS: Dict[str, Tuple[float, float]] = {     # metric: (target, tolerance used for scoring)
    "goals": (2.7, 0.15),
    "shots_on_target": (8.5, 0.8),
    "fouls": (22.0, 2.0),
    "yellow_cards": (4.0, 0.4),
    "red_cards": (0.15, 0.05),
    "nil_nil_rate": (0.075, 0.02),
    "favourite_win_rate": (0.72, 0.04),   # top-3 v bottom-3 club of the same league: real odds ~70-75%
}
REPORT_ONLY = ["draw_rate", "shots", "injuries", "substitutions", "top_scorer_share", "distinct_scorers"]


def build_fixtures(n: int = 300, seed: int = 7, db_path=None) -> List[dict]:
    rnd = random.Random(seed)
    conn = connect(db_path or app_config.DB_PATH)
    try:
        svc = MatchService(conn)
        teams = [t for t in svc.list_teams() if t["league"] in LEAGUES]
        by_league: Dict[str, list] = {}
        for t in teams:
            by_league.setdefault(t["league"], []).append(t)
        referees = svc.list_referees()
        cache: Dict[tuple, dict] = {}

        def team(tid, formation):
            if (tid, formation) not in cache:
                cache[(tid, formation)] = svc.build_team(tid, formation)
            return cache[(tid, formation)]

        fixtures = []
        for i in range(n):
            league = rnd.choice(LEAGUES)
            h, a = rnd.sample(by_league[league], 2)
            ref = rnd.choice(referees)
            fixtures.append({
                "home": team(h["id"], rnd.choice(app_config.FORMATIONS)),
                "away": team(a["id"], rnd.choice(app_config.FORMATIONS)),
                "referee": {"rating": ref["rating"], "patience": bool(ref["patience"])},
                "seed": 1000 + i,
            })
        return fixtures
    finally:
        conn.close()


def build_mismatches(seeds_per_pair: int = 2, db_path=None) -> List[dict]:
    """Top-3 v bottom-3 (by squad rating) of each league, home and away. 'favourite' marks the strong side."""
    conn = connect(db_path or app_config.DB_PATH)
    try:
        svc = MatchService(conn)
        referee = {"rating": 9, "patience": True}
        fixtures, seed = [], 50_000
        for league in LEAGUES:
            ranked = sorted((t for t in svc.list_teams() if t["league"] == league), key=lambda t: -t["avg_overall"])
            for strong in ranked[:3]:
                for weak in ranked[-3:]:
                    s, w = svc.build_team(strong["id"], "4-3-3"), svc.build_team(weak["id"], "4-4-2")
                    for _ in range(seeds_per_pair):
                        seed += 1
                        fixtures.append({"home": s, "away": w, "referee": referee, "seed": seed, "favourite": "home"})
                        seed += 1
                        fixtures.append({"home": w, "away": s, "referee": referee, "seed": seed, "favourite": "away"})
        return fixtures
    finally:
        conn.close()


def favourite_win_rate(cfg: EngineConfig, fixtures: List[dict]) -> float:
    wins = 0
    for fx in fixtures:
        r = simulate_match(fx["home"], fx["away"], fx["referee"], seed=fx["seed"], config=cfg)
        wins += r["winner"] == fx["favourite"]
    return wins / len(fixtures)


def measure(cfg: EngineConfig, fixtures: List[dict], mismatches: List[dict] = None) -> Dict[str, float]:
    totals = {k: 0.0 for k in ["goals", "shots", "shots_on_target", "fouls", "yellow_cards", "red_cards",
                               "injuries", "substitutions"]}
    draws = nil_nil = 0
    top_share: List[float] = []
    scorers_per_team: List[int] = []
    for fx in fixtures:
        r = simulate_match(fx["home"], fx["away"], fx["referee"], seed=fx["seed"], config=cfg)
        draws += r["winner"] == "draw"
        nil_nil += r["score"]["home"] + r["score"]["away"] == 0
        for side in ("home", "away"):
            s = r["teams"][side]["stats"]
            totals["shots"] += s["shots"]
            totals["shots_on_target"] += s["shots_on_target"]
            totals["fouls"] += s["fouls"]
            totals["yellow_cards"] += s["yellow_cards"]
            totals["red_cards"] += s["red_cards"]
            totals["substitutions"] += s["substitutions"]
            goals = [p["goals"] for p in r["teams"][side]["players"] if p["goals"]]
            totals["goals"] += sum(goals)
            if sum(goals):
                top_share.append(max(goals) / sum(goals))
                scorers_per_team.append(len(goals))
        totals["injuries"] += sum(1 for e in r["events"] if e["type"] == "INJURY")
    n = len(fixtures)
    out = {k: v / n for k, v in totals.items()}
    out["draw_rate"] = draws / n
    out["nil_nil_rate"] = nil_nil / n
    out["favourite_win_rate"] = favourite_win_rate(cfg, mismatches) if mismatches else float("nan")
    out["top_scorer_share"] = statistics.mean(top_share) if top_share else 0.0
    out["distinct_scorers"] = statistics.mean(scorers_per_team) if scorers_per_team else 0.0
    return out


def error(metrics: Dict[str, float]) -> float:
    return sum(((metrics[k] - t) / tol) ** 2 for k, (t, tol) in TARGETS.items() if metrics[k] == metrics[k])


TUNABLE = {   # name: (kind, step) - multiplicative steps for rates/divisors, additive for thresholds
    "attack_rate": ("mul", 0.12), "save_rate": ("mul", 0.12), "foul_rate": ("mul", 0.12),
    "defender_divisor": ("mul", 0.06), "shot_noise": ("mul", 0.15), "shot_cap": ("add", 0.1),
    "foul_threshold": ("add", 0.03), "yellow_threshold": ("add", 0.02), "red_threshold": ("add", 0.02),
    "aggressive_foul_weight": ("mul", 0.2), "booked_foul_weight": ("mul", 0.25),
}


def search(start: EngineConfig, fixtures: List[dict], mismatches: List[dict] = None, rounds: int = 8,
           verbose: bool = True) -> EngineConfig:
    best, best_err = start, error(measure(start, fixtures, mismatches))
    if verbose:
        print(f"start error {best_err:.2f}")
    for rnd_i in range(rounds):
        improved = False
        for name, (kind, step) in TUNABLE.items():
            for direction in (+1, -1):
                value = getattr(best, name)
                new = value * (1 + direction * step) if kind == "mul" else value + direction * step
                if name == "booked_foul_weight" and new > 1.0:
                    continue
                cand = replace(best, **{name: round(new, 4)})
                if cand.foul_threshold > cand.yellow_threshold or cand.yellow_threshold > cand.red_threshold:
                    continue
                err = error(measure(cand, fixtures, mismatches))
                if err < best_err:
                    best, best_err, improved = cand, err, True
                    if verbose:
                        print(f"  round {rnd_i + 1}: {name} -> {getattr(best, name)}  error {best_err:.2f}")
                    break
        if not improved:
            break
    return best


def report(fixtures: List[dict], mismatches: List[dict]) -> None:
    rows = {"java": measure(JAVA, fixtures, mismatches), "calibrated": measure(CALIBRATED, fixtures, mismatches)}
    print(f"{len(fixtures)} same-league fixtures from the top-5 leagues\n")
    print(f"{'metric (per match)':22s}{'target':>9s}{'java':>11s}{'calibrated':>12s}")
    for k in list(TARGETS) + REPORT_ONLY:
        target = f"{TARGETS[k][0]:.2f}" if k in TARGETS else "-"
        print(f"{k:22s}{target:>9s}{rows['java'][k]:>11.2f}{rows['calibrated'][k]:>12.2f}")
    print(f"\nerror vs targets: java {error(rows['java']):.1f}, calibrated {error(rows['calibrated']):.1f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--fixtures", type=int, default=300)
    args = parser.parse_args()
    fx = build_fixtures(args.fixtures)
    mm = build_mismatches(seeds_per_pair=2)
    if args.search:
        tuned = search(CALIBRATED, fx, mm)
        print("\nTuned constants:", {k: getattr(tuned, k) for k in TUNABLE})
        print("\nOn fresh fixtures:")
        fresh, fresh_mm = build_fixtures(args.fixtures, seed=99), build_mismatches(seeds_per_pair=3)
        for f in fresh_mm:
            f["seed"] += 900_000
        m = measure(tuned, fresh, fresh_mm)
        print({k: round(m[k], 2) for k in list(TARGETS) + REPORT_ONLY})
    else:
        report(fx, mm)
