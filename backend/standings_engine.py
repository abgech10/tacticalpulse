"""
Standings engine (chunk 5). Pure Python: results + rules -> ranked table. Used by the tier leagues
(default rules, unchanged behaviour) and by custom championships.

Ranking: points first, then the rule's tie-breakers in order, then name (always last, alphabetical,
case-insensitive) as the final deterministic rule.

Head-to-head is computed on a mini-table of ONLY the teams still tied at that point. When any
criterion splits a tied group into smaller groups, each smaller group is ranked again with the FULL
order from the start, so head-to-head values are recomputed among just the remaining teams (the
usual mistake is to keep using the mini-table of the larger group).
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Sequence, Tuple

TIEBREAKERS = ("goal_difference", "goals_scored", "h2h_points", "h2h_goal_difference", "wins", "name")
TIEBREAKER_LABEL = {"goal_difference": "Goal difference", "goals_scored": "Goals scored",
                    "h2h_points": "Head-to-head points", "h2h_goal_difference": "Head-to-head goal difference",
                    "wins": "Number of wins", "name": "Name"}
DEFAULT_TIEBREAKERS = ["goal_difference", "goals_scored", "h2h_points", "name"]
DEFAULT_POINTS = (3, 1, 0)
# What the tier leagues have always used (3/1/0, goal difference, goals scored, name).
LEAGUE_RULES = {"points": DEFAULT_POINTS, "tiebreakers": ["goal_difference", "goals_scored", "name"]}

Match = Tuple[int, int, int, int]          # (home id, away id, home goals, away goals), in the order played


def normalize_rules(rules: Dict) -> Dict:
    """Validate and complete a rules dict: points (win, draw, loss) and tie-breakers with 'name' last."""
    points = tuple(int(x) for x in rules.get("points", DEFAULT_POINTS))
    if len(points) != 3:
        raise ValueError("Points need three numbers: win, draw, loss")
    win, draw, loss = points
    if not (0 <= loss <= draw <= win <= 10) or win == 0:
        raise ValueError("Points must satisfy 0 <= loss <= draw <= win <= 10, with win above 0")
    order = [str(t) for t in rules.get("tiebreakers", DEFAULT_TIEBREAKERS)]
    unknown = [t for t in order if t not in TIEBREAKERS]
    if unknown:
        raise ValueError(f"Unknown tie-breaker: {', '.join(unknown)}")
    if len(set(order)) != len(order):
        raise ValueError("Each tie-breaker can be used once")
    order = [t for t in order if t != "name"] + ["name"]          # name is always the final rule
    return {"points": points, "tiebreakers": order}


def _table(team_ids: Iterable[int], matches: Sequence[Match], points: Tuple[int, int, int]) -> Dict[int, Dict]:
    pw, pd, pl = points
    rows = {t: {"p": 0, "w": 0, "d": 0, "l": 0, "gf": 0, "ga": 0, "pts": 0, "form": []} for t in team_ids}
    for home, away, hg, ag in matches:
        for me, mine, theirs in ((home, hg, ag), (away, ag, hg)):
            if me not in rows:
                continue
            r = rows[me]
            r["p"] += 1
            r["gf"] += mine
            r["ga"] += theirs
            if mine > theirs:
                r["w"] += 1; r["pts"] += pw; r["form"].append("W")
            elif mine < theirs:
                r["l"] += 1; r["pts"] += pl; r["form"].append("L")
            else:
                r["d"] += 1; r["pts"] += pd; r["form"].append("D")
    for r in rows.values():
        r["gd"] = r["gf"] - r["ga"]
    return rows


def rank(teams: Sequence[Dict], matches: Sequence[Match], rules: Dict) -> List[Dict]:
    """`teams`: dicts with at least 'id' and 'name' (other keys are copied through).
    Returns the table: one dict per team with p, w, d, l, gf, ga, gd, pts, form (last 5), position."""
    rules = normalize_rules(rules)
    points = rules["points"]
    ids = [t["id"] for t in teams]
    by_id = {t["id"]: t for t in teams}
    overall = _table(ids, matches, points)
    criteria = ["points"] + [c for c in rules["tiebreakers"] if c != "name"]

    def values(criterion: str, group: List[int]) -> Dict[int, int]:
        if criterion == "points":
            return {t: overall[t]["pts"] for t in group}
        if criterion == "goal_difference":
            return {t: overall[t]["gd"] for t in group}
        if criterion == "goals_scored":
            return {t: overall[t]["gf"] for t in group}
        if criterion == "wins":
            return {t: overall[t]["w"] for t in group}
        members = set(group)
        mini = _table(group, [m for m in matches if m[0] in members and m[1] in members], points)
        key = "pts" if criterion == "h2h_points" else "gd"
        return {t: mini[t][key] for t in group}

    def by_name(group: List[int]) -> List[int]:
        return sorted(group, key=lambda t: (str(by_id[t]["name"]).lower(), t))

    def resolve(group: List[int]) -> List[int]:
        if len(group) <= 1:
            return list(group)
        for criterion in criteria:
            vals = values(criterion, group)
            levels = sorted(set(vals.values()), reverse=True)
            if len(levels) > 1:
                ordered: List[int] = []
                for level in levels:
                    ordered += resolve([t for t in group if vals[t] == level])   # full order again on the sub-tie
                return ordered
        return by_name(group)

    table = []
    for pos, t in enumerate(resolve(by_name(ids)), 1):
        row = {**by_id[t], **{k: v for k, v in overall[t].items() if k != "form"}}
        row["form"] = overall[t]["form"][-5:]
        row["position"] = pos
        table.append(row)
    return table
