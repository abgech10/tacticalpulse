"""
One player pool (v6-C8c): every player in `players` ages and grows at the season end, by the rules of
backend/growth.py, so the bot clubs, the market and the managers' squads all read the same values, and those values
change from one season to the next.

Pool seasons
  meta 'pool_season' counts the pool's season ends (0 = the dataset as shipped, FIFA 21). A league is tagged with
  the pool season its season started in (fantasy_leagues.pool_season) and a manager's membership with the pool season
  he joined in (league_members.pool_season: his season start).
  The pool season ends when a league whose season started in the current pool season finishes. With one manager that
  is every season end. When several managers' seasons overlap, the first of those leagues to finish ends it, and a
  league that started before the pool last moved on does not end it again: the pool ages once per season, however
  many leagues run side by side.

The season end, for every player in the pool
  1. his values during the ending pool season are kept in pool_history (season N: overall and age);
  2. overall: growth.season_change(overall, age, stats, division): the age curve for everyone; the goal and assist
     bonus (with its cap) for a player who played in the league that ends the pool season; that league's division
     step for the players of its clubs (the managers' squads and the bot clubs); kept within 1-99, one decimal;
  3. rating (= overall / 10, what the engine reads) and price (the unchanged pricing function) follow the overall;
  4. age: from the birthdate on the pool's new date (POOL_START_DATE plus N + 1 years) where it is stored, else + 1;
  5. nobody retires from the pool: retirement stays a squad matter (league_service), so every club keeps its players;
  6. every club's avg_overall (the mean of its 11 best, as the seed computes it) follows; the pool season is N + 1.
"""
from __future__ import annotations

import random
import sqlite3
import statistics
from datetime import date
from typing import Any, Dict, Iterable, Optional, Tuple

from backend import config
from backend.services.pricing import initial_price


def current(conn: sqlite3.Connection) -> int:
    """The current pool season (the number of pool season ends so far)."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'pool_season'").fetchone()
    return int(row[0]) if row else 0


def pool_date(season: int) -> date:
    """The pool's date in a pool season: POOL_START_DATE plus that many years."""
    start = date.fromisoformat(config.POOL_START_DATE)
    try:
        return start.replace(year=start.year + season)
    except ValueError:                                   # 29 February in a year without it
        return start.replace(year=start.year + season, day=28)


def age_on(birthdate: str, when: date) -> int:
    born = date.fromisoformat(birthdate)
    return when.year - born.year - ((when.month, when.day) < (born.month, born.day))


def next_age(age: int, birthdate: Optional[str], season_after: int) -> int:
    """His age in pool season `season_after`: from the birthdate where it is stored, otherwise one year more."""
    if birthdate:
        try:
            return age_on(birthdate, pool_date(season_after))
        except ValueError:
            pass
    return age + 1


def values_at(conn: sqlite3.Connection, season: Optional[int], player_ids: Iterable[int]) -> Dict[int, Tuple[float, int]]:
    """{player_id: (overall, age)} during pool season `season`. The current season (or None) reads the players table;
    an earlier one reads pool_history. A player missing from the history keeps his current values."""
    ids = sorted(set(player_ids))
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    now = {r[0]: (r[1], r[2]) for r in conn.execute(f"SELECT id, overall, age FROM players WHERE id IN ({marks})", ids)}
    if season is None or season >= current(conn):
        return now
    kept = {r[0]: (r[1], r[2]) for r in conn.execute(
        f"SELECT player_id, overall, age FROM pool_history WHERE season = ? AND player_id IN ({marks})", [season, *ids])}
    return {pid: kept.get(pid, value) for pid, value in now.items()}


def club_average(overalls) -> float:
    """teams.avg_overall: the mean overall of a club's 11 best players (as the seed computes it)."""
    top = sorted(overalls, reverse=True)[:11]
    return round(statistics.mean(top), 2) if top else 0.0


def end_season(conn: sqlite3.Connection, stats: Dict[int, Dict[str, int]], divisions: Dict[int, Optional[str]],
               seed: Any) -> Dict[str, Any]:
    """End the current pool season for every player (see the module notes). `stats`: {player_id: goals, assists,
    minutes} in the league that ends it; `divisions`: {player_id: division} for the players of its clubs. Runs inside
    the caller's transaction; the caller commits. Returns a summary."""
    from backend import growth as G                       # growth imports divisions, which imports the squad service
    season = current(conn)
    rng = random.Random(f"pool:{seed}:{season}")         # only growth's retirement draw uses it; the pool ignores it
    rows = conn.execute("SELECT id, team_id, overall, age, birthdate, value_eur FROM players ORDER BY id").fetchall()
    conn.executemany("INSERT OR IGNORE INTO pool_history(season, player_id, overall, age) VALUES (?, ?, ?, ?)",
                     [(season, r[0], r[2], r[3]) for r in rows])
    updates, by_club, deltas = [], {}, []
    for pid, team_id, overall, age, birthdate, value_eur in rows:
        change = G.season_change(overall, age, stats.get(pid), divisions.get(pid), rng)
        new = round(G.clamp(change["new"]), 1)
        updates.append((new, round(new / 10, 2), initial_price(new, value_eur), next_age(age, birthdate, season + 1), pid))
        by_club.setdefault(team_id, []).append(new)
        deltas.append(new - overall)
    conn.executemany("UPDATE players SET overall = ?, rating = ?, price = ?, age = ? WHERE id = ?", updates)
    conn.executemany("UPDATE teams SET avg_overall = ? WHERE id = ?",
                     [(club_average(values), team_id) for team_id, values in by_club.items()])
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('pool_season', ?)", (str(season + 1),))
    return {"ended": season, "season": season + 1, "players": len(rows),
            "played": sum(1 for s in stats.values() if s.get("minutes", 0) > 0),
            "risers": sum(1 for d in deltas if d > 0), "fallers": sum(1 for d in deltas if d < 0),
            "mean_change": round(statistics.mean(deltas), 2) if deltas else 0.0}
