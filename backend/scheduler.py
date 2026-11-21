"""
Round-robin fixture scheduler (chunk 5). Pure function of (teams, legs, seed): same input, same fixtures.

1. Circle method: the teams are shuffled with the seed; one team is fixed and the others rotate, each
   rotation is a matchday. An odd number of teams gets a bye (one team rests each matchday).
2. Venues: the canonical orientation (see _circle) already keeps every team within MAX_STREAK home or
   away games in a row. A repair pass (flipping single fixtures, pairs never change) stays as a safety
   net and validate() checks the result, so a bad schedule can never be saved.
3. Second leg: the first leg mirrored with home and away reversed.
4. validate() checks every rule and the scheduler raises ScheduleError instead of returning a bad schedule.
"""
from __future__ import annotations

import random
from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

MAX_STREAK = 2              # from the brief: never more than 2 home or 2 away games in a row in a leg
REPAIR_LIMIT = 10_000       # GUESS: venue flips tried before giving up (never reached in tests: 4-20 teams)

Fixture = Tuple[int, int, int]   # (matchday, home, away)


class ScheduleError(ValueError):
    pass


def _circle(teams: List[Optional[int]]) -> List[List[Tuple[Optional[int], Optional[int]]]]:
    """Canonical round-robin (circle method, de Werra's orientation): the last team is fixed and plays
    team r in round r (home on even rounds); the others pair up as (r+k, r-k) around the circle, with the
    home side alternating with k. This gives the minimum number of breaks (two home or two away games in
    a row), at most one per team, so no team ever has three in a row. Verified for 4-21 teams."""
    n = len(teams)
    m = n - 1
    rounds = []
    for r in range(m):
        pairs = []
        a, b = teams[r], teams[-1]
        pairs.append((a, b) if r % 2 == 0 else (b, a))
        for k in range(1, n // 2):
            x, y = teams[(r + k) % m], teams[(r - k) % m]
            pairs.append((x, y) if k % 2 == 1 else (y, x))
        rounds.append(pairs)
    return rounds


def _streaks(leg: List[Fixture], team: int) -> List[Tuple[int, str]]:
    """The team's venues in matchday order within a leg: [(matchday, 'H' or 'A'), ...] (byes skipped)."""
    seq = []
    for md, h, a in sorted(leg):
        if h == team:
            seq.append((md, "H"))
        elif a == team:
            seq.append((md, "A"))
    return seq


def _violations(leg: List[Fixture], teams: Sequence[int]) -> List[Tuple[int, List[int]]]:
    """(team, matchdays of a run longer than MAX_STREAK) for every violation."""
    out = []
    for t in teams:
        seq = _streaks(leg, t)
        run = [seq[0]] if seq else []
        for item in seq[1:]:
            if item[1] == run[-1][1]:
                run.append(item)
            else:
                if len(run) > MAX_STREAK:
                    out.append((t, [m for m, _ in run]))
                run = [item]
        if len(run) > MAX_STREAK:
            out.append((t, [m for m, _ in run]))
    return out


def _repair(leg: List[Fixture], teams: Sequence[int]) -> List[Fixture]:
    leg = list(leg)
    for _ in range(REPAIR_LIMIT):
        bad = _violations(leg, teams)
        if not bad:
            return leg
        team, run = bad[0]
        fixed = False
        # flip the venue of one game inside the run (middle first), if that does not add a new violation
        for md in sorted(run[1:-1] or run, key=lambda m: abs(m - run[len(run) // 2])) + list(run):
            idx = next(i for i, f in enumerate(leg) if f[0] == md and team in (f[1], f[2]))
            trial = list(leg)
            m, h, a = trial[idx]
            trial[idx] = (m, a, h)
            if len(_violations(trial, teams)) < len(bad):
                leg, fixed = trial, True
                break
        if not fixed:
            raise ScheduleError(f"Could not balance home and away games (team {team}, matchdays {run})")
    raise ScheduleError("Home/away repair did not finish")


def round_robin(team_ids: Sequence[int], legs: int = 2, seed: int = 0) -> List[Fixture]:
    """All fixtures (matchday, home, away) for a single (legs=1) or double (legs=2) round-robin."""
    teams = list(team_ids)
    if legs not in (1, 2):
        raise ScheduleError("Legs must be 1 or 2")
    if len(teams) < 2 or len(set(teams)) != len(teams):
        raise ScheduleError("Need at least two different teams")
    rnd = random.Random(seed)
    order: List[Optional[int]] = list(teams)
    rnd.shuffle(order)
    if len(order) % 2:
        order.append(None)                                     # bye
    first = [(r + 1, h, a) for r, pairs in enumerate(_circle(order)) for h, a in pairs if h is not None and a is not None]
    first = _repair(first, teams)
    rounds = len(order) - 1
    fixtures = list(first)
    if legs == 2:
        fixtures += [(md + rounds, a, h) for md, h, a in first]
    fixtures.sort()
    validate(fixtures, teams, legs)
    return fixtures


def validate(fixtures: Sequence[Fixture], team_ids: Sequence[int], legs: int) -> Dict:
    """Raise ScheduleError if any rule is broken; otherwise return a small report."""
    teams = list(team_ids)
    n = len(teams)
    rounds = n - 1 if n % 2 == 0 else n
    per_leg = n * (n - 1) // 2
    if len(fixtures) != per_leg * legs:
        raise ScheduleError(f"Expected {per_leg * legs} fixtures, got {len(fixtures)}")
    if any(not (1 <= md <= rounds * legs) for md, _, _ in fixtures):
        raise ScheduleError("Matchday out of range")
    by_md = defaultdict(list)
    for md, h, a in fixtures:
        if h == a or h not in teams or a not in teams:
            raise ScheduleError("Fixture with an unknown team or a team against itself")
        by_md[md] += [h, a]
    for md, playing in by_md.items():
        if len(playing) != len(set(playing)):
            raise ScheduleError(f"A team plays twice on matchday {md}")
        if len(playing) != 2 * (n // 2):
            raise ScheduleError(f"Matchday {md} does not have {n // 2} games")
    for leg in range(legs):
        lo, hi = leg * rounds + 1, (leg + 1) * rounds
        part = [f for f in fixtures if lo <= f[0] <= hi]
        pairs = [frozenset((h, a)) for _, h, a in part]
        if len(set(pairs)) != per_leg:
            raise ScheduleError(f"In leg {leg + 1} a pair does not meet exactly once")
        bad = _violations(part, teams)
        if bad:
            raise ScheduleError(f"Leg {leg + 1}: more than {MAX_STREAK} home or away games in a row for team {bad[0][0]}")
    if legs == 2:
        first = sorted((md, h, a) for md, h, a in fixtures if md <= rounds)
        second = sorted((md - rounds, a, h) for md, h, a in fixtures if md > rounds)
        if first != second:
            raise ScheduleError("The second leg is not the first leg mirrored")
    homes = {t: sum(1 for _, h, _ in fixtures if h == t) for t in teams}
    return {"teams": n, "legs": legs, "matchdays": rounds * legs, "fixtures": len(fixtures),
            "home_games_min": min(homes.values()), "home_games_max": max(homes.values())}
