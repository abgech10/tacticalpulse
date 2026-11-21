"""
Growth and ageing (v6-C7d, chunk 7c Part 4): a manager's players change once per season, at the season-end step.

These are simple rules of this project, not FIFA's internal ones. Every constant is a GUESS in backend/config.py.

    change = age change + performance bonus + division step          (in overall points, then kept within 1-99)

    age            21 and under +3.0 | 22-25 +1.0 | 26-29 0 | 30-33 -1.0 | 34-35 -2.0 | 36 and over -3.0
    performance    +0.15 per league goal, +0.08 per league assist, at most +2.0 together; nothing for a player who
                   did not play a minute in the season
    division       +0.3 per division above E (a Division A team's players develop 1.2 points faster than in E)
    retirement     at 36 and over: 15% at 36, plus 10% for every year over 36, drawn once per season

Then the player is one year older. Growth changes ratings (the engine reads rating = overall / 10) and values (the
unchanged pricing function applied to the new overall). It never changes the match engine's formulas. Bots (real
clubs) do not grow; friendlies do not count.
"""
from __future__ import annotations

import random
from typing import Any, Dict, Optional

from backend import config
from backend.divisions import steps_above_bottom


def age_change(age: int) -> float:
    if age <= 21:
        return config.GROW_YOUNG
    if age <= 25:
        return config.GROW_PRIME
    if age <= 29:
        return 0.0
    if age <= 33:
        return -config.DECLINE_EARLY
    if age <= 35:
        return -config.DECLINE_LATE
    return -config.DECLINE_OLD


def performance_bonus(goals: int, assists: int, minutes: int) -> float:
    if minutes <= 0:
        return 0.0
    return min(config.GROW_PERF_CAP, goals * config.GROW_GOAL + assists * config.GROW_ASSIST)


def division_step(division: Optional[str]) -> float:
    return config.DIVISION_GROWTH_STEP * steps_above_bottom(division) if division else 0.0


def retirement_chance(age: int) -> float:
    if age < config.RETIRE_FROM_AGE:
        return 0.0
    return min(1.0, config.RETIRE_CHANCE + config.RETIRE_CHANCE_STEP * (age - config.RETIRE_FROM_AGE))


def clamp(overall: float) -> float:
    return max(float(config.RATING_MIN), min(float(config.RATING_MAX), overall))


def season_change(overall: float, age: int, stats: Optional[Dict[str, int]], division: Optional[str],
                  rng: random.Random) -> Dict[str, Any]:
    """One player's end of season. `overall` and `age` are his values during the season (growth so far included),
    `stats` his league goals, assists and minutes in it, `division` the division he played in.
    Returns the parts, the new overall (within 1-99), the new age and whether he retires."""
    stats = stats or {}
    parts = {"age": age_change(age),
             "performance": performance_bonus(stats.get("goals", 0), stats.get("assists", 0), stats.get("minutes", 0)),
             "division": division_step(division)}
    new = round(clamp(overall + sum(parts.values())), 2)
    chance = retirement_chance(age)
    retires = chance > 0 and rng.random() < chance               # one draw per player who can retire
    return {"old": overall, "new": new, "change": round(new - overall, 2), "parts": parts, "age": age,
            "new_age": age + 1, "retirement_chance": chance, "retires": retires}
