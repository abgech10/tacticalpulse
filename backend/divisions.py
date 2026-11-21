"""
Divisions A (top) to E (v6-C7d, chunk 7c Part 2). They replace the three tiers Elite / Pro / Challenger.

A team's rating is the existing squad_strength(): the mean overall of its best XI (best goalkeeper + best 10
outfield players), for a manager's squad and for a real club (a bot) alike. The cut points and the gap live in
backend/config.py (DIVISION_CUTS, DIVISION_GAP); they were measured with tools/verification/divisions_measure.py
on the bot squads and a sample of user squads (README, v6-C7d).

  * a team exactly on a cut point is in the higher division (rating >= the division's lowest rating);
  * managers are placed when they join and again at every new season (league_service);
  * bots are real clubs with their real players: each new league draws its bots from the clubs whose rating lies
    inside the league's division band, so a Division A bot has Division A players.
"""
from __future__ import annotations

import random
import sqlite3
import statistics
from typing import Any, Dict, List, Optional, Tuple

from backend import config
from backend.services.squad_service import MAX_PER_CLUB, SQUAD_RULES, SQUAD_SIZE, START_BUDGET, squad_strength

LETTERS: Tuple[str, ...] = tuple(letter for letter, _ in config.DIVISION_CUTS)      # ("A", "B", "C", "D", "E")


def division_of(rating: float) -> str:
    """The division of a team rating. A rating exactly on a cut point lands in the higher division."""
    for letter, low in config.DIVISION_CUTS:
        if rating >= low:
            return letter
    return LETTERS[-1]


def band(letter: str) -> Tuple[float, Optional[float]]:
    """(lowest rating, first rating of the division above or None for A): a team is in the band when
    low <= rating < high."""
    i = LETTERS.index(letter)
    low = config.DIVISION_CUTS[i][1]
    high = config.DIVISION_CUTS[i - 1][1] if i > 0 else None
    return low, high


def in_band(rating: float, letter: str) -> bool:
    low, high = band(letter)
    return rating >= low and (high is None or rating < high)


def is_division(tier: Optional[str]) -> bool:
    """New leagues store their division letter in fantasy_leagues.tier; older ones keep Elite / Pro / Challenger."""
    return tier in LETTERS


def name(letter: str) -> str:
    return f"Division {letter}"


def steps_above_bottom(letter: str) -> int:
    """E = 0, D = 1, ... A = 4 (growth's division step and the title points use the same order)."""
    return len(LETTERS) - 1 - LETTERS.index(letter)


def move(old: Optional[str], new: Optional[str]) -> Optional[str]:
    """'up', 'down' or 'same' from one season's division to the next; None when either is not a division."""
    if not (is_division(old) and is_division(new)):
        return None
    a, b = LETTERS.index(old), LETTERS.index(new)
    return "up" if b < a else "down" if b > a else "same"


# ---------------------------------------------------------------- bots (real clubs)
_CLUB_CACHE: Dict[tuple, Dict[int, float]] = {}


def _cache_key(conn: sqlite3.Connection) -> tuple:
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    count, top = conn.execute("SELECT COUNT(*), MAX(id) FROM players").fetchone()
    season = conn.execute("SELECT value FROM meta WHERE key = 'pool_season'").fetchone()      # v6-C8c
    return path, count, top, season[0] if season else "0"


def club_ratings(conn: sqlite3.Connection) -> Dict[int, float]:
    """{team_id: rating} for every real club that can field a team (a goalkeeper and 11 players). The players only
    change at a pool season end (v6-C8c, backend/pool.py), so the result is kept per database file and pool season."""
    key = _cache_key(conn)
    if key not in _CLUB_CACHE:
        by_club: Dict[int, List[Dict[str, Any]]] = {}
        for team_id, role, overall in conn.execute("SELECT team_id, role, overall FROM players"):
            by_club.setdefault(team_id, []).append({"role": role, "overall": overall})
        _CLUB_CACHE[key] = {tid: squad_strength(players) for tid, players in by_club.items()
                            if any(p["role"] == "Goalkeeper" for p in players) and len(players) >= 11}
    return _CLUB_CACHE[key]


def clubs_in(conn: sqlite3.Connection, letter: str) -> List[Dict[str, Any]]:
    """The real clubs inside a division's band, best first."""
    ratings = club_ratings(conn)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM teams")}
    rows = [{"id": tid, "name": names[tid], "rating": r} for tid, r in ratings.items()
            if tid in names and in_band(r, letter)]
    return sorted(rows, key=lambda c: (-c["rating"], c["name"]))


def bots_for(conn: sqlite3.Connection, letter: str, needed: int, seed: int) -> List[Dict[str, Any]]:
    """`needed` bot clubs for a league of this division, drawn at random (seeded by the league) from the clubs
    inside the band. Only if the band held too few clubs would the nearest clubs outside it fill the rest."""
    inside = clubs_in(conn, letter)
    rnd = random.Random(seed)
    if len(inside) >= needed:
        return rnd.sample(inside, needed)
    low, high = band(letter)
    taken = {c["id"] for c in inside}
    ratings = club_ratings(conn)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM teams")}

    def distance(r: float) -> float:
        return low - r if r < low else (r - high if high is not None and r >= high else 0.0)
    outside = sorted(((distance(r), tid) for tid, r in ratings.items() if tid not in taken and tid in names))
    extra = [{"id": tid, "name": names[tid], "rating": ratings[tid]} for _, tid in outside[:needed - len(inside)]]
    return inside + extra


def overview(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Every division with its band, the number of real clubs in it and their average rating (what its bots
    look like), for the league and team pages."""
    out = []
    for letter in LETTERS:
        clubs = clubs_in(conn, letter)
        low, high = band(letter)
        out.append({"division": letter, "name": name(letter), "low": low, "high": high, "clubs": len(clubs),
                    "average": round(statistics.mean(c["rating"] for c in clubs), 1) if clubs else None,
                    "title_points": config.DIVISION_TITLE_POINTS[letter]})
    return out


# ---------------------------------------------------------------- user squads (measurement and tests)
def sample_user_squads(conn: sqlite3.Connection, n: int, seed: int = 7) -> List[float]:
    """Ratings of `n` valid 16-player squads (2 GK, 5 D, 5 M, 4 A, at most 3 per club, 100.0M budget, the budget
    reserve rule), built three ways, a third each: random affordable picks, spending the budget evenly (each pick
    within 1.0M of the money left per empty place) and stars first (best rating first, with some randomness).
    Buying by rating per million is left out: it fills the squad with 4.0M players rated about 55, as the tests'
    cheapest squads do; such squads simply land in Division E."""
    rng = random.Random(seed)
    pool = [dict(zip(("id", "role", "overall", "price", "club"), r))
            for r in conn.execute("SELECT id, role, overall, price, team_id FROM players ORDER BY id")]
    floor = min(p["price"] for p in pool)
    out = []
    for i in range(n):
        how = ("random", "even", "stars")[i % 3]
        if how == "stars":
            order = sorted(pool, key=lambda p: -p["overall"] * rng.uniform(0.95, 1.05))
        else:
            order = rng.sample(pool, len(pool))
        squad, budget, clubs = [], START_BUDGET, {}
        for p in order:
            if len(squad) == SQUAD_SIZE:
                break
            if sum(q["role"] == p["role"] for q in squad) >= SQUAD_RULES[p["role"]] or clubs.get(p["club"], 0) >= MAX_PER_CLUB:
                continue
            if budget - p["price"] < (SQUAD_SIZE - len(squad) - 1) * floor - 1e-9:
                continue
            if how == "even" and abs(p["price"] - budget / (SQUAD_SIZE - len(squad))) > 1.0:
                continue
            squad.append(p)
            budget -= p["price"]
            clubs[p["club"]] = clubs.get(p["club"], 0) + 1
        if len(squad) == SQUAD_SIZE:
            out.append(squad_strength(squad))
    return out


def split(values: List[float]) -> Dict[str, List[float]]:
    """Ratings grouped by division with the configured cut points."""
    groups: Dict[str, List[float]] = {letter: [] for letter in LETTERS}
    for v in values:
        groups[division_of(v)].append(v)
    return groups


def gaps(values: List[float]) -> Dict[str, Any]:
    """Average rating per division and the gap between each pair of neighbours (A-B, B-C, C-D, D-E)."""
    groups = split(values)
    means = {k: (statistics.mean(v) if v else None) for k, v in groups.items()}
    pairs = {f"{a}-{b}": (round(means[a] - means[b], 2) if means[a] is not None and means[b] is not None else None)
             for a, b in zip(LETTERS, LETTERS[1:])}
    return {"sizes": {k: len(v) for k, v in groups.items()}, "means": {k: (round(m, 2) if m is not None else None)
                                                                          for k, m in means.items()}, "gaps": pairs}
