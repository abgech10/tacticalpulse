"""
Player attribute scores used by the tactics system (Sprint 5).

Three 0-100 scores are computed once (seeder for new databases, migration for existing ones)
from FIFA 21 columns and stored on `players`:

  ath_score  (athletic)  -> suits OVERLAPPING full-backs
  tech_score (technical) -> suits INVERTED full-backs
  def_score  (defensive / aerial) -> suits STAY-AND-FORM-A-BACK-THREE (and makeshift centre-backs)

The weights below are design choices (not measured); they are named constants so the
report can list them.
"""
from __future__ import annotations

import json
from typing import Dict, Optional

# column in players_21.csv -> short key stored in players.attrs (JSON), shown in "why" tooltips
ATTRIBUTE_COLUMNS = {
    "movement_sprint_speed": "sprint_speed",
    "movement_acceleration": "acceleration",
    "power_stamina": "stamina",
    "attacking_short_passing": "short_passing",
    "skill_ball_control": "ball_control",
    "skill_dribbling": "dribbling",
    "attacking_heading_accuracy": "heading",
    "power_strength": "strength",
    "mentality_interceptions": "interceptions",
    "defending_standing_tackle": "standing_tackle",
    # v6-C2 (tactical roles): the attributes the new role fits need
    "attacking_crossing": "crossing",
    "attacking_finishing": "finishing",
    "skill_long_passing": "long_passing",
    "mentality_vision": "vision",
    "mentality_positioning": "positioning",
    "movement_agility": "agility",
    "mentality_composure": "composure",
    "defending_marking": "marking",
}
ROLE_ATTRIBUTES = ("crossing", "finishing", "long_passing", "vision", "positioning", "agility", "composure", "marking")

ATH_WEIGHTS = {"sprint_speed": 0.40, "acceleration": 0.35, "stamina": 0.25}
TECH_WEIGHTS = {"short_passing": 0.40, "ball_control": 0.35, "dribbling": 0.25}
DEF_WEIGHTS = {"height": 0.20, "heading": 0.20, "strength": 0.20, "interceptions": 0.15, "standing_tackle": 0.25}
HEIGHT_LOW_CM, HEIGHT_HIGH_CM = 165, 200      # mapped to 0..100 for the height part of def_score
CB_BONUS = 8                                  # a listed CB position adds this to def_score (cap 100)
MISSING_VALUE = 50                            # used when the CSV has no value (rare)

# Players that count as "full-back or centre-back" when ranking fit percentiles
DEFENDER_POSITIONS = {"LB", "RB", "LWB", "RWB", "CB"}


def _num(value, default=MISSING_VALUE) -> float:
    try:
        text = str(value).strip()
        if not text:
            return float(default)
        # FIFA cells can look like "78+2"; the base value is what we want
        return float(text.split("+")[0].split("-")[0])
    except (TypeError, ValueError):
        return float(default)


def extract_attrs(row: Dict[str, str]) -> Dict[str, int]:
    attrs = {short: int(round(_num(row.get(col)))) for col, short in ATTRIBUTE_COLUMNS.items()}
    attrs["height_cm"] = int(round(_num(row.get("height_cm"), 180)))
    return attrs


def height_points(height_cm: float) -> float:
    return max(0.0, min(100.0, (height_cm - HEIGHT_LOW_CM) / (HEIGHT_HIGH_CM - HEIGHT_LOW_CM) * 100.0))


def compute_scores(attrs: Dict[str, int], positions: str) -> Dict[str, int]:
    ath = sum(attrs[k] * w for k, w in ATH_WEIGHTS.items())
    tech = sum(attrs[k] * w for k, w in TECH_WEIGHTS.items())
    parts = dict(attrs, height=height_points(attrs["height_cm"]))
    defence = sum(parts[k] * w for k, w in DEF_WEIGHTS.items())
    if "CB" in position_list(positions):
        defence += CB_BONUS
    clamp = lambda x: int(round(max(0.0, min(100.0, x))))
    return {"ath_score": clamp(ath), "tech_score": clamp(tech), "def_score": clamp(defence)}


def position_list(positions: Optional[str]) -> list:
    return [p.strip().upper() for p in (positions or "").split(",") if p.strip()]


# ------------------------------------------------------------------ role scores (v6-C2)
# One 0-100 score per tactical role, from the player's attributes. Weights are design choices (GUESS), like the
# full-back scores above; the fit is the score's percentile among players of the role's position group.
ROLE_SCORE_WEIGHTS = {   # GUESS (all weights)
    # full-back
    "underlapping":     {"short_passing": 0.35, "dribbling": 0.30, "stamina": 0.35},
    # centre-backs
    "stopper":          {"heading": 0.25, "strength": 0.25, "standing_tackle": 0.30, "height": 0.20},
    "build_up":         {"short_passing": 0.45, "ball_control": 0.30, "composure": 0.25},
    "release_medium":   {"long_passing": 0.40, "short_passing": 0.30, "vision": 0.30},
    "clear_long":       {"long_passing": 0.40, "heading": 0.30, "strength": 0.30},
    # defensive midfielder (6/8)
    "zonal":            {"interceptions": 0.45, "marking": 0.35, "composure": 0.20},
    "man":              {"marking": 0.35, "standing_tackle": 0.30, "stamina": 0.20, "sprint_speed": 0.15},
    "vertical":         {"vision": 0.40, "long_passing": 0.30, "short_passing": 0.30},
    "retain":           {"short_passing": 0.45, "ball_control": 0.30, "composure": 0.25},
    "long_ball":        {"long_passing": 0.60, "vision": 0.40},
    # creative midfielder (10)
    "drift_wide":       {"dribbling": 0.35, "crossing": 0.35, "acceleration": 0.30},
    "stay_central":     {"short_passing": 0.35, "vision": 0.40, "ball_control": 0.25},
    "free_roam":        {"dribbling": 0.35, "vision": 0.30, "stamina": 0.35},
    "third_midfielder": {"stamina": 0.35, "interceptions": 0.35, "standing_tackle": 0.30},
    # winger: the three actions, and width
    "dribble":          {"dribbling": 0.45, "ball_control": 0.25, "agility": 0.15, "acceleration": 0.15},
    "early_cross":      {"crossing": 0.70, "vision": 0.30},
    "accurate_pass":    {"short_passing": 0.45, "vision": 0.35, "ball_control": 0.20},
    "wide":             {"sprint_speed": 0.40, "acceleration": 0.30, "crossing": 0.30},
    "narrow":           {"dribbling": 0.35, "finishing": 0.35, "short_passing": 0.30},
    # striker
    "false_nine":       {"short_passing": 0.35, "vision": 0.35, "ball_control": 0.30},
}
# When a database built before v6-C2 has not been filled yet, a missing attribute borrows a related one.
ROLE_ATTRIBUTE_PROXY = {"crossing": "short_passing", "finishing": "dribbling", "long_passing": "short_passing",
                        "vision": "short_passing", "positioning": "dribbling", "agility": "acceleration",
                        "composure": "ball_control", "marking": "standing_tackle"}
# Which positions form the comparison group of each role's percentile fit.
ROLE_GROUP_POSITIONS = {
    "fullbacks_and_cbs": DEFENDER_POSITIONS,
    "centre_backs": {"CB"},
    "central_midfielders": {"CM", "CDM", "CAM"},
    "wingers": {"LW", "RW", "LM", "RM"},
    "strikers": {"ST", "CF"},
}
ROLE_GROUP = {"underlapping": "fullbacks_and_cbs", "stopper": "centre_backs", "build_up": "centre_backs",
              "release_medium": "centre_backs", "clear_long": "centre_backs", "zonal": "central_midfielders",
              "man": "central_midfielders", "vertical": "central_midfielders", "retain": "central_midfielders",
              "long_ball": "central_midfielders", "drift_wide": "central_midfielders",
              "stay_central": "central_midfielders", "free_roam": "central_midfielders",
              "third_midfielder": "central_midfielders", "dribble": "wingers", "early_cross": "wingers",
              "accurate_pass": "wingers", "wide": "wingers", "narrow": "wingers", "false_nine": "strikers"}


def role_score(attrs: Optional[Dict], role: str) -> Optional[int]:
    """0-100 suitability for a tactical role, or None when the player has no attributes (synthetic test squads)."""
    if not attrs or role not in ROLE_SCORE_WEIGHTS:
        return None
    parts = dict(attrs)
    parts["height"] = height_points(attrs.get("height_cm", 180))
    total = 0.0
    for key, weight in ROLE_SCORE_WEIGHTS[role].items():
        value = parts.get(key)
        if value is None:
            value = parts.get(ROLE_ATTRIBUTE_PROXY.get(key, ""), MISSING_VALUE)
        total += float(value) * weight
    return int(round(max(0.0, min(100.0, total))))


def player_columns(row: Dict[str, str]) -> Dict[str, object]:
    """Everything the players table stores for the tactics system, from one CSV row."""
    positions = ", ".join(position_list(row.get("player_positions")))
    attrs = extract_attrs(row)
    return {"positions": positions, "height_cm": attrs["height_cm"], "attrs": json.dumps(attrs),
            **compute_scores(attrs, positions), "sofifa_id": int(_num(row.get("sofifa_id"), 0))}
