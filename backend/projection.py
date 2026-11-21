"""
Season projection (chunk 5B). Pure Python: no Flask, no database.

1. Pair distributions: every remaining (home, away) pairing is simulated PAIR_RUNS times with the real
   engine's fast path (no commentary). Seeds come from (championship, home, away, run), so the same
   pairing always gets the same sample (common random numbers) and results are reproducible.
2. Season runs: PROJECTION_RUNS times, every remaining fixture draws one score from its pairing's sample;
   the final table is ranked with the championship's own points and tie-breakers (standings_engine).
3. Per club: title, top-N and bottom-M probabilities with Wilson 95% intervals, expected points and
   expected final position.

Running the full engine for every fixture in every season run would cost runs x fixtures matches
(1,000 x 190 = 190,000 for 20 clubs at mid-season); sampling from per-pair distributions costs
pairings x PAIR_RUNS (190 x 60 = 11,400) plus cheap table rankings.
"""
from __future__ import annotations

import hashlib
import math
import random
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from backend.standings_engine import rank

PAIR_RUNS = 60              # GUESS: simulated matches per remaining pairing (brief: start at about 60)
PROJECTION_RUNS = 1000      # GUESS: simulated seasons (brief default)
TOP_N_DEFAULT = 4           # brief default
BOTTOM_M_DEFAULT = 3        # brief default
CHECK_EVERY = 25            # season runs between progress reports / cancel checks


class Cancelled(Exception):
    pass


def pair_seed(championship_id: int, home: int, away: int, run: int) -> int:
    digest = hashlib.sha256(f"proj:{championship_id}:{home}:{away}:{run}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % 2_000_000_000 + 1


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """Wilson score interval for k successes out of n (95% by default)."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def zones_for(n_teams: int, top_n: Optional[int], bottom_m: Optional[int]) -> Tuple[int, int]:
    """Top N and bottom M, clamped so they make sense for small championships (at most half the clubs)."""
    top = TOP_N_DEFAULT if top_n is None else int(top_n)
    bottom = BOTTOM_M_DEFAULT if bottom_m is None else int(bottom_m)
    cap = max(1, n_teams // 2)
    return max(1, min(top, cap)), max(1, min(bottom, cap))


def project(teams: Sequence[Dict], played: Sequence[Tuple[int, int, int, int]], remaining: Sequence[Tuple[int, int]],
            samples: Dict[Tuple[int, int], List[Tuple[int, int]]], rules: Dict, runs: int = PROJECTION_RUNS,
            seed: int = 1, top_n: Optional[int] = None, bottom_m: Optional[int] = None,
            progress: Optional[Callable[[float], None]] = None, cancelled: Optional[Callable[[], bool]] = None) -> Dict:
    """Monte Carlo over the rest of the season. `teams`: [{'id', 'name', ...}]; `played`: (home, away, hg, ag);
    `remaining`: (home, away) fixtures; `samples`: (home, away) -> list of simulated (hg, ag)."""
    n = len(teams)
    top, bottom = zones_for(n, top_n, bottom_m)
    ids = [t["id"] for t in teams]
    count = {t: {"title": 0, "top": 0, "bottom": 0, "pts": 0, "pos": 0} for t in ids}
    rng = random.Random(seed)
    played = list(played)
    runs = runs if remaining else 1                     # nothing left to play: one run is the final table
    for r in range(runs):
        drawn = [(h, a, *samples[(h, a)][rng.randrange(len(samples[(h, a)]))]) for h, a in remaining]
        table = rank(teams, played + drawn, rules)
        for row in table:
            c = count[row["id"]]
            c["pts"] += row["pts"]
            c["pos"] += row["position"]
            c["title"] += row["position"] == 1
            c["top"] += row["position"] <= top
            c["bottom"] += row["position"] > n - bottom
        if (r + 1) % CHECK_EVERY == 0:
            if cancelled and cancelled():
                raise Cancelled()
            if progress:
                progress((r + 1) / runs)
    current = {row["id"]: row for row in rank(teams, played, rules)}
    out = []
    for t in teams:
        c = count[t["id"]]
        prob = lambda k: {"p": round(k / runs, 4), "lo": round(wilson(k, runs)[0], 4), "hi": round(wilson(k, runs)[1], 4)}
        out.append({"id": t["id"], "name": t["name"], **{k: t[k] for k in t if k not in ("id", "name")},
                    "title": prob(c["title"]), "top": prob(c["top"]), "bottom": prob(c["bottom"]),
                    "expected_points": round(c["pts"] / runs, 2), "expected_position": round(c["pos"] / runs, 2),
                    "points_now": current[t["id"]]["pts"], "position_now": current[t["id"]]["position"]})
    out.sort(key=lambda x: (x["expected_position"], -x["expected_points"], x["name"]))
    return {"runs": runs, "remaining_fixtures": len(remaining), "top_n": top, "bottom_m": bottom, "seed": seed,
            "teams": out}
