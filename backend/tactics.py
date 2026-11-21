"""
Tactics model (Sprint 5, tactical roles v6-C2). Pure Python: no Flask, no database.

A `Tactics` value describes one side's choices. Effects on the match are computed in this
module only (compute_effects), so the preview shown to the manager and the engine use the same numbers.

Roles are OPTIONS, NOT COMMANDS (v6-C2): a role shifts the probabilities of what a player tries, and the
player's attributes decide how often it works (see the winger action profiles used by the engine). Every
role's default is neutral: with every role on "default" the match is exactly what it was before roles existed.

Every number marked GUESS is a design choice that the balance lab (backend/tactics_lab.py)
measures and tunes; none comes from real-world data.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Dict, List, Optional

FULLBACK_ROLES = ("default", "overlapping", "underlapping", "inverted", "stay_back_three")
CB_STYLES = ("default", "ball_playing", "stopper")
LEVELS = ("low", "medium", "high")
# v6-C2 roles (A1). "default" is always the neutral, pre-roles behaviour.
CB_DISTRIBUTION = ("default", "build_up", "release_medium", "clear_long")
DM_MARKING = ("default", "zonal", "man")
DM_PASSING = ("default", "vertical", "retain", "long_ball")
CAM_ROLES = ("default", "drift_wide", "stay_central", "free_roam", "third_midfielder")
WINGER_STYLES = ("default", "dribble", "early_cross", "accurate_pass")
WINGER_WIDTHS = ("default", "wide", "narrow")
STRIKER_ROLES = ("default", "false_nine")      # default = out-and-out 9

# setting -> (allowed values, line, what the setting is about). The line is what "a role outside its line" means.
SETTINGS = {
    "fullback_left": (FULLBACK_ROLES, "defence", "left full-back"),
    "fullback_right": (FULLBACK_ROLES, "defence", "right full-back"),
    "cb_style": (CB_STYLES, "defence", "centre-backs (style)"),
    "defensive_line": (LEVELS, "team", "defensive line"),
    "pressing": (LEVELS, "team", "pressing"),
    "cb_distribution": (CB_DISTRIBUTION, "defence", "centre-backs (distribution)"),
    "dm_marking": (DM_MARKING, "midfield", "defensive midfielder (6/8) marking"),
    "dm_passing": (DM_PASSING, "midfield", "defensive midfielder (6/8) passing"),
    "cam_role": (CAM_ROLES, "midfield", "creative midfielder (10)"),
    "winger_left": (WINGER_STYLES, "attack", "left winger"),
    "winger_right": (WINGER_STYLES, "attack", "right winger"),
    "winger_left_width": (WINGER_WIDTHS, "attack", "left winger width"),
    "winger_right_width": (WINGER_WIDTHS, "attack", "right winger width"),
    "striker": (STRIKER_ROLES, "attack", "striker"),
}
# The app's formations are three-number shapes; 4-2-3-1, 3-4-1-2 and the 4-4-2 diamond are played as these.
THIRD_MID_FORMATIONS = ("4-5-1", "3-5-2", "4-4-2")

# Which 0-100 attribute score decides how well a player suits a full-back role.
ROLE_SCORE = {"overlapping": "ath_score", "inverted": "tech_score", "stay_back_three": "def_score"}
ROLE_LABEL = {"overlapping": "Overlapping", "inverted": "Inverted", "stay_back_three": "Stay and form a back three",
              "underlapping": "Underlapping", "default": "Balanced"}

# Fit = the player's score as a percentile among all full-backs and centre-backs in the database.
FIT_GOOD_PERCENTILE = 0.66   # GUESS: top third is a good fit
FIT_OK_PERCENTILE = 0.33     # GUESS: middle third is OK, bottom third is poor

# share of the role's benefit, share of the role's risk (from the sprint brief)
FIT_SHARES = {"good": (1.0, 0.5), "ok": (0.6, 1.0), "poor": (0.2, 1.5)}
POOR_FIT_EXTRA_MISTAKES = 0.15   # GUESS: extra chance that a poor-fit player's action in his lane fails


@dataclass(frozen=True)
class Tactics:
    fullback_left: str = "default"
    fullback_right: str = "default"
    cb_style: str = "default"
    defensive_line: str = "medium"
    pressing: str = "medium"
    # v6-C2 roles
    cb_distribution: str = "default"
    dm_marking: str = "default"
    dm_passing: str = "default"
    cam_role: str = "default"
    winger_left: str = "default"
    winger_right: str = "default"
    winger_left_width: str = "default"
    winger_right_width: str = "default"
    striker: str = "default"

    def __post_init__(self):
        for field, (allowed, line, what) in SETTINGS.items():
            value = getattr(self, field)
            if value in allowed:
                continue
            owners = [f for f, (vals, ln, _) in SETTINGS.items() if value in vals and ln not in ("team", line)]
            if owners:
                o_line, o_what = SETTINGS[owners[0]][1], SETTINGS[owners[0]][2]
                raise ValueError(f"'{value}' is a {o_what} role ({o_line}), not a {what} role ({line}). "
                                 f"{field} must be one of {', '.join(allowed)}")
            raise ValueError(f"{field} must be one of {', '.join(allowed)}")

    @classmethod
    def from_dict(cls, data: Optional[Dict]) -> "Tactics":
        data = data or {}
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"Unknown tactic setting: {', '.join(sorted(unknown))}")
        return cls(**data)

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)

    def is_neutral(self) -> bool:
        return self == Tactics()

    def for_formation(self, formation) -> "Tactics":
        """Roles that the formation has no player for go back to default: full-back roles and centre-back style only
        in a back four (owner decision 2), winger roles only with wide players, the 10 joining as a third
        midfielder only in 4-5-1 / 3-5-2 / 4-4-2 (the app's 4-2-3-1, 3-4-1-2 and diamond)."""
        changes = {}
        if not is_back_four(formation):
            changes.update(fullback_left="default", fullback_right="default", cb_style="default")
        if not has_wingers(formation):
            changes.update(winger_left="default", winger_right="default", winger_left_width="default",
                           winger_right_width="default")
        if self.cam_role == "third_midfielder" and formation_text(formation) not in THIRD_MID_FORMATIONS:
            changes["cam_role"] = "default"
        if not changes:
            return self
        new = replace(self, **changes)
        return self if new == self else new


def formation_text(formation) -> str:
    if isinstance(formation, str):
        return formation
    return "-".join(str(int(x)) for x in formation)


def is_back_four(formation) -> bool:
    if isinstance(formation, str):
        formation = tuple(int(x) for x in formation.split("-"))
    return int(formation[0]) == 4


def winger_slot(formation, side: str) -> Optional[str]:
    """The slot that plays as the winger on one side: a wide forward, else a wide midfielder (None in 5-3-2)."""
    from backend import formation as F
    names = {s["slot"] for s in F.slots(formation)}
    for slot in (("LW", "LM") if side == "L" else ("RW", "RM")):
        if slot in names:
            return slot
    return None


def has_wingers(formation) -> bool:
    return winger_slot(formation, "L") is not None


def available_roles(formation) -> Dict[str, bool]:
    """Which role controls the formation has a player for (the tactics card hides the rest, with a note)."""
    return {"fullbacks": is_back_four(formation), "cb_style": is_back_four(formation), "cb_distribution": True,
            "dm": True, "cam": True, "third_midfielder": formation_text(formation) in THIRD_MID_FORMATIONS,
            "wingers": has_wingers(formation), "striker": True}


def fit_level(score: Optional[float], threshold: Dict[str, float]) -> str:
    """'good' / 'ok' / 'poor' for a score, given the stored percentile cut-offs of that score."""
    if score is None:
        return "ok"
    if score >= threshold["good"]:
        return "good"
    if score >= threshold["ok"]:
        return "ok"
    return "poor"


def role_fit(player: Dict, role: str, thresholds: Dict[str, Dict[str, float]]) -> Optional[str]:
    """Fit of one player for a full-back role, or None for the neutral role."""
    if role == "underlapping":
        return role_fit_of(player, "underlapping", thresholds)
    if role not in ROLE_SCORE:
        return None
    score_key = ROLE_SCORE[role]
    return fit_level(player.get(score_key), thresholds[score_key])


def fit_reason(player: Dict, role: str) -> str:
    """Short human explanation for the fit ring tooltip, e.g. 'Sprint 91, acceleration 88, stamina 80'."""
    attrs = player.get("attrs") or {}
    keys = {"overlapping": [("sprint_speed", "Sprint"), ("acceleration", "acceleration"), ("stamina", "stamina")],
            "inverted": [("short_passing", "Short passing"), ("ball_control", "ball control"), ("dribbling", "dribbling")],
            "stay_back_three": [("height_cm", "Height"), ("heading", "heading"), ("strength", "strength"),
                                ("standing_tackle", "tackling")]}.get(role)
    if keys is None:
        from backend.services.attributes import ROLE_SCORE_WEIGHTS
        names = {"height": "height_cm"}
        keys = [(names.get(k, k), k.replace("_", " ").capitalize() if i == 0 else k.replace("_", " "))
                for i, k in enumerate(ROLE_SCORE_WEIGHTS.get(role, {}))]
    parts = []
    for key, label in keys:
        if key in attrs:
            parts.append(f"{label} {attrs[key]}{' cm' if key == 'height_cm' else ''}")
    return ", ".join(parts)


# =====================================================================================
# Effects (Slice 1). Every number here is a GUESS, tuned with the balance lab in Slice 3.
# =====================================================================================
from dataclasses import field as _field

# Measured on FIFA 21 (meta 'fit_thresholds'); used when the caller has no database at hand.
DEFAULT_FIT_THRESHOLDS = {"ath_score": {"good": 70, "ok": 62}, "tech_score": {"good": 63, "ok": 55},
                          "def_score": {"good": 73, "ok": 60}}
# v6-C2: role scores (backend/services/attributes.ROLE_SCORE_WEIGHTS), percentile cut-offs among the role's position
# group, measured on FIFA 21 (players with a club). The database stores its own under fit_thresholds["roles"].
DEFAULT_ROLE_THRESHOLDS = {
    "underlapping": {"good": 65, "ok": 57}, "stopper": {"good": 70, "ok": 64}, "build_up": {"good": 62, "ok": 54},
    "release_medium": {"good": 57, "ok": 48}, "clear_long": {"good": 67, "ok": 60}, "zonal": {"good": 58, "ok": 51},
    "man": {"good": 60, "ok": 55}, "vertical": {"good": 67, "ok": 61}, "retain": {"good": 69, "ok": 62},
    "long_ball": {"good": 66, "ok": 60}, "drift_wide": {"good": 66, "ok": 58}, "stay_central": {"good": 68, "ok": 62},
    "free_roam": {"good": 69, "ok": 62}, "third_midfielder": {"good": 66, "ok": 55}, "dribble": {"good": 73, "ok": 67},
    "early_cross": {"good": 65, "ok": 58}, "accurate_pass": {"good": 67, "ok": 60}, "wide": {"good": 74, "ok": 68},
    "narrow": {"good": 67, "ok": 61}, "false_nine": {"good": 64, "ok": 57},
}
# A player without an attribute dict (synthetic test squads) is judged on the related 0-100 composite instead.
ROLE_FALLBACK_SCORE = {
    "underlapping": "tech_score", "stopper": "def_score", "build_up": "tech_score", "release_medium": "tech_score",
    "clear_long": "def_score", "zonal": "def_score", "man": "ath_score", "vertical": "tech_score",
    "retain": "tech_score", "long_ball": "tech_score", "drift_wide": "ath_score", "stay_central": "tech_score",
    "free_roam": "ath_score", "third_midfielder": "def_score", "dribble": "tech_score", "early_cross": "tech_score",
    "accurate_pass": "tech_score", "wide": "ath_score", "narrow": "tech_score", "false_nine": "tech_score",
}


def role_score_of(player: Dict, role: str) -> Optional[float]:
    """0-100 suitability for a v6-C2 role: from the attributes, else from the related composite score."""
    from backend.services.attributes import role_score
    score = role_score(player.get("attrs"), role)
    return score if score is not None else player.get(ROLE_FALLBACK_SCORE[role])


def role_fit_of(player: Dict, role: str, thresholds: Optional[Dict]) -> str:
    """'good' / 'ok' / 'poor' for a v6-C2 role (percentile cut-offs of the role score)."""
    from backend.services.attributes import role_score
    thresholds = thresholds or DEFAULT_FIT_THRESHOLDS
    score = role_score(player.get("attrs"), role)
    if score is not None:
        cut = (thresholds.get("roles") or {}).get(role) or DEFAULT_ROLE_THRESHOLDS[role]
        return fit_level(score, cut)
    key = ROLE_FALLBACK_SCORE[role]
    return fit_level(player.get(key), thresholds.get(key) or DEFAULT_FIT_THRESHOLDS[key])


# What each choice does. "benefit" parts are scaled by the fit's benefit share, "risk" parts by
# its risk share. lane_weight: where attacks go (and how dangerous they are); exposure: counter-
# attack risk in a lane; chance / resistance / foul: multipliers - 1; possession: share points.
# flank_weight: both flanks' lane weights; centre_bonus: extra shot quality for attacks through the middle.
EFFECTS = {   # GUESS (all values)
    "fb_overlapping":  {"benefit": {"lane_weight": 0.45, "chance": 0.06},
                        "risk": {"exposure": 0.30}},
    "fb_inverted":     {"benefit": {"centre_weight": 0.25, "possession": 0.02, "chance": 0.03},
                        "risk": {"exposure": 0.10, "lane_weight": -0.15}},
    "fb_stay_back_three": {"benefit": {"exposure": -0.12, "resistance": 0.04},
                           "risk": {"lane_weight": -0.30, "chance": -0.04}},
    "cb_ball_playing": {"benefit": {"possession": 0.02, "chance": 0.04}, "risk": {"centre_exposure": 0.12}},
    # A3 (v6-C2): the stopper was the best live option in 45% of the standard test states. It now buys less
    # resistance and steps out of the line to win duels (fouls, space through the middle). See STOPPER_REBALANCE.
    "cb_stopper":      {"benefit": {"resistance": 0.035}, "risk": {"foul": 0.15, "possession": -0.01,
                                                                     "centre_exposure": 0.05}},
    "line_high":       {"benefit": {"chance": 0.08, "possession": 0.02}, "risk": {"all_exposure": 0.08}},   # lab: was 0.12
    "line_low":        {"benefit": {"resistance": 0.05}, "risk": {"chance": -0.10, "possession": -0.02}},   # lab: was 0.07
    "press_high":      {"benefit": {"chance": 0.10, "possession": 0.02}, "risk": {"foul": 0.25, "all_exposure": 0.05}},   # lab: chance was 0.08
    "press_low":       {"benefit": {"resistance": 0.02, "foul": -0.20}, "risk": {"chance": -0.07}},          # lab: was 0.03
    # ---- v6-C2 roles (A1) ----
    "fb_underlapping": {"benefit": {"centre_weight": 0.15, "chance": 0.04}, "risk": {"exposure": 0.18}},
    "cb_build_up":     {"benefit": {"possession": 0.03, "chance": 0.02}, "risk": {"centre_exposure": 0.10}},
    "cb_release_medium": {"benefit": {"chance": 0.03}, "risk": {"possession": -0.01}},
    "cb_clear_long":   {"benefit": {"chance": 0.03, "resistance": 0.02}, "risk": {"possession": -0.03}},
    "dm_zonal":        {"benefit": {"resistance": 0.03, "foul": -0.05}, "risk": {"chance": -0.01}},
    "dm_man":          {"benefit": {"resistance": 0.04}, "risk": {"foul": 0.12, "centre_exposure": 0.06}},
    "dm_vertical":     {"benefit": {"chance": 0.04}, "risk": {"possession": -0.02, "centre_exposure": 0.06}},
    "dm_retain":       {"benefit": {"possession": 0.03, "centre_exposure": -0.05}, "risk": {"chance": -0.03}},
    "dm_long_ball":    {"benefit": {"flank_weight": 0.10, "chance": 0.02}, "risk": {"possession": -0.03}},
    "cam_drift_wide":  {"benefit": {"flank_weight": 0.15}, "risk": {"centre_weight": -0.10}},
    "cam_stay_central": {"benefit": {"centre_weight": 0.20}, "risk": {"flank_weight": -0.05}},
    "cam_free_roam":   {"benefit": {"chance": 0.05}, "risk": {"all_exposure": 0.04}},
    "cam_third_midfielder": {"benefit": {"resistance": 0.03, "possession": 0.02}, "risk": {"chance": -0.04}},
    "w_dribble":       {"benefit": {"lane_weight": 0.10}, "risk": {"exposure": 0.06}},
    "w_early_cross":   {"benefit": {"chance": 0.02}, "risk": {"possession": -0.01}},
    "w_accurate_pass": {"benefit": {"possession": 0.01}, "risk": {"chance": -0.01}},
    "w_wide":          {"benefit": {"lane_weight": 0.20}, "risk": {"chance": -0.01}},
    "w_narrow":        {"benefit": {"centre_weight": 0.15, "chance": 0.02}, "risk": {"lane_weight": -0.20}},
    "st_false_nine":   {"benefit": {"centre_weight": 0.15, "possession": 0.02}, "risk": {"chance": -0.02}},
}
STOPPER_REBALANCE = {"before": {"benefit": {"resistance": 0.06}, "risk": {"foul": 0.10, "possession": -0.01}},
                     "fit_before": "def_score among full-backs and centre-backs",
                     "fit_after": "stopper score (heading, strength, tackling, height) among centre-backs"}

# Matchups: (choice, opponent style) -> which side of the bet grows, by how much, and why. GUESS
MATCHUPS = [
    ("fb_overlapping", "park_the_bus", "benefit", 1.4, "overlapping full-backs stretch a deep block"),
    ("fb_overlapping", "counter_attack", "risk", 1.6, "a counter-attacking side punishes the space behind"),
    ("line_high", "counter_attack", "risk", 1.5, "pacey attackers run in behind a high line"),
    ("line_high", "park_the_bus", "benefit", 1.25, "a high line squeezes a team that sits deep"),
    ("fb_inverted", "park_the_bus", "benefit", 1.3, "inverted full-backs add control against a low block"),
    ("fb_inverted", "high_press", "risk", 1.6, "a high press traps full-backs who drift inside"),
    ("press_high", "possession", "benefit", 1.3, "pressing unsettles a patient passing side"),
    ("line_low", "wing_play", "benefit", 1.2, "a deep line has bodies ready for the crosses"),
]
# v6-C2 (A2): matchups with the opponent's defensive line. GUESS
LINE_MATCHUPS = [
    ("cb_clear_long", "high", "benefit", 1.6, "a long release finds the space behind a high defensive line"),
]

# ---- A2: role interactions. Every value is a GUESS, tuned in the balance lab. "collision" ones warn on the
# tactics card and are named in the match report; "synergy" ones are listed as bonuses.
INTERACTIONS = {
    "overlap_wide": {"kind": "collision", "cross_success": -0.12, "turnovers": 0.08, "lane_weight": -0.10,
                     "text": "Overlapping {fb} and a wide {w} share the {side} lane: crosses succeed less often and "
                             "more moves break down there"},
    "overlap_narrow": {"kind": "synergy", "lane_weight": 0.10, "chance": 0.02,
                       "text": "Overlapping {fb} and a narrow {w}: the winger comes inside and leaves the {side} "
                               "flank to the overlap"},
    "underlap_narrow": {"kind": "synergy", "centre_bonus": 0.04,
                        "text": "Underlapping {fb} and a narrow {w} open the channel: a small bonus to central shots"},
    "inverted_false9": {"kind": "collision", "centre_weight": 0.12, "flank_weight": -0.12,
                        "text": "Inverted full-back and a false 9 both come inside: a stronger middle, weaker flanks"},
    "buildup_retain": {"kind": "synergy", "possession": 0.02, "centre_exposure": -0.06,
                       "text": "Build-up centre-backs and a retaining 6/8: more possession, fewer counter risks"},
}

# ---- Winger actions (A1, "options, not commands"). Used by the engine for attacks down a winger's lane when he
# has any role (style or width); with both on default the engine draws nothing new. GUESS (all values).
ACTIONS = ("dribble", "cross", "pass")
ACTION_ROLE_SCORE = {"dribble": "dribble", "cross": "early_cross", "pass": "accurate_pass"}
ACTION_PREFERENCE = 3.0          # the instructed action is this many times as likely as each other one
ACTION_WIDTH = {"wide": {"cross": 1.5}, "narrow": {"dribble": 1.3, "pass": 1.3, "cross": 0.6}}
ACTION_SKILL_PULL = 1.5          # a player leans towards what he is good at: weight x (score / 65) ^ 1.5
ACTION_SUCCESS = {"dribble": (0.75, 0.30), "cross": (0.75, 0.25), "pass": (0.84, 0.20)}   # p = a + b x (score-65)/30
ACTION_SUCCESS_RANGE = (0.25, 0.95)   # calibrated (lab): a median winger ~ no role, a strong one better, a weak one worse
ACTION_BONUS = {"dribble": 0.10, "cross": 0.08, "pass": 0.05}   # extra shot quality after it works
FALSE_NINE_BOX_PRESENCE = 0.6    # a false 9 leaves the box: crosses are worth this share of their bonus

STYLES = ("park_the_bus", "high_press", "possession", "wing_play", "counter_attack", "balanced")
STYLE_LABEL = {"park_the_bus": "Park the bus", "high_press": "High press", "possession": "Possession",
               "wing_play": "Wing play", "counter_attack": "Counter-attack", "balanced": "Balanced"}
STYLE_TACTICS = {   # what a computer-run club with that style plays
    "park_the_bus": {"defensive_line": "low", "pressing": "low", "fullback_left": "stay_back_three",
                     "fullback_right": "default", "cb_style": "stopper"},
    "high_press": {"defensive_line": "high", "pressing": "high"},
    "possession": {"fullback_left": "inverted", "fullback_right": "inverted", "cb_style": "ball_playing"},
    "wing_play": {"fullback_left": "overlapping", "fullback_right": "overlapping"},
    "counter_attack": {"defensive_line": "low", "pressing": "medium"},
}
BOT_STYLE_ORDER = ("park_the_bus", "high_press", "possession", "wing_play", "counter_attack")
# A computer-run club plays a formation that suits its style (full-back roles need a back four).
STYLE_FORMATION = {"park_the_bus": "5-3-2", "high_press": "4-3-3", "possession": "4-3-3",
                   "wing_play": "4-4-2", "counter_attack": "4-5-1", "balanced": "4-4-2"}
COUNTER_PACE = 72          # GUESS: mean athletic score of a side's attackers that makes it a counter threat
LANE_NAME = {"L": "left", "C": "centre", "R": "right"}


def bot_style(team_id: int) -> str:
    return BOT_STYLE_ORDER[int(team_id) % len(BOT_STYLE_ORDER)]


def style_tactics(style: str, formation) -> "Tactics":
    return Tactics.from_dict(STYLE_TACTICS.get(style, {})).for_formation(formation)


def opponent_style(tactics: "Tactics", attackers_pace: Optional[float] = None) -> str:
    """A one-word description of how a side plays, from its tactics (and attackers' pace)."""
    t = tactics
    if t.pressing == "high":
        return "high_press"
    if t.defensive_line == "low" and t.pressing == "low":
        return "park_the_bus"
    if t.defensive_line == "low":
        return "counter_attack"
    if "overlapping" in (t.fullback_left, t.fullback_right):
        return "wing_play"
    if "inverted" in (t.fullback_left, t.fullback_right) or t.cb_style == "ball_playing":
        return "possession"
    if (attackers_pace or 0) >= COUNTER_PACE and t.defensive_line != "high":
        return "counter_attack"          # no explicit plan, but pace up front makes them a counter threat
    return "balanced"


@dataclass
class Effects:
    chance_mult: float = 1.0
    resistance_mult: float = 1.0
    foul_mult: float = 1.0
    possession: float = 0.0
    lane_weight: Dict[str, float] = _field(default_factory=lambda: {"L": 1.0, "C": 1.0, "R": 1.0})
    exposure: Dict[str, float] = _field(default_factory=lambda: {"L": 0.0, "C": 0.0, "R": 0.0})
    mistakes: Dict[str, float] = _field(default_factory=lambda: {"L": 0.0, "C": 0.0, "R": 0.0})
    tags: Dict[str, str] = _field(default_factory=dict)        # lane -> tag of the tactic acting there
    lines: list = _field(default_factory=list)                 # preview lines for the UI
    # v6-C2
    lane_bonus: Dict[str, float] = _field(default_factory=lambda: {"L": 0.0, "C": 0.0, "R": 0.0})
    turnovers: Dict[str, float] = _field(default_factory=lambda: {"L": 0.0, "C": 0.0, "R": 0.0})
    actions: Dict[str, Dict] = _field(default_factory=dict)    # lane -> winger action profile (engine)
    box_presence: float = 1.0                                  # share of a cross's bonus a striker can use
    interactions: list = _field(default_factory=list)          # A2: active role interactions (card and report)
    mistake_by: Dict[str, str] = _field(default_factory=dict)  # lane -> name of the poor-fit player behind the mistakes

    def to_dict(self) -> Dict:
        return asdict(self)

    @property
    def warnings(self) -> List[Dict]:
        return [i for i in self.interactions if i["kind"] == "collision"]


def _avg_shares(fits) -> tuple:
    fits = [f for f in fits if f]
    if not fits:
        return 1.0, 1.0
    b = sum(FIT_SHARES[f][0] for f in fits) / len(fits)
    r = sum(FIT_SHARES[f][1] for f in fits) / len(fits)
    return b, r


def _fit_for(players, score_key, thresholds):
    return [fit_level(p.get(score_key), thresholds[score_key]) for p in players]


def _worst(fits):
    order = {"poor": 0, "ok": 1, "good": 2}
    fits = [f for f in fits if f]
    return min(fits, key=lambda f: order[f]) if fits else None


# ------------------------------------------------------------------ who holds each role (v6-C2)
CM_SLOTS = ("LCM", "CM", "RCM")
CB_SLOTS = ("LCB", "CB", "RCB")
ROLE_WORD = {   # how a role reads in a sentence ("Left winger: dribble")
    "underlapping": "underlapping", "build_up": "build-up play", "release_medium": "release a medium ball",
    "clear_long": "clear it long", "zonal": "zonal marking", "man": "man marking", "vertical": "vertical passes",
    "retain": "keep the ball", "long_ball": "long balls", "drift_wide": "drift wide", "stay_central": "stay central",
    "free_roam": "free roam", "third_midfielder": "join as a third midfielder", "dribble": "dribble",
    "early_cross": "early crosses", "accurate_pass": "accurate passes", "wide": "stay wide", "narrow": "come narrow",
    "false_nine": "false 9", "stopper": "stopper", "ball_playing": "ball-playing", "overlapping": "overlapping",
    "inverted": "inverted", "stay_back_three": "stay back in a back three",
}


def the_ten(t: "Tactics", by_slot: Dict, thresholds) -> Optional[str]:
    """Slot of the creative midfielder: the central midfielder who suits the chosen 10 role best."""
    if t.cam_role == "default":
        return None
    cms = [s for s in CM_SLOTS if s in by_slot]
    if len(cms) < 2:
        return None
    return max(cms, key=lambda s: ((role_score_of(by_slot[s], t.cam_role) or 0), -CM_SLOTS.index(s)))


def the_nine(t: "Tactics", by_slot: Dict) -> Optional[str]:
    """Slot of the striker the striker role applies to: the ST, else the pair's better false 9."""
    if "ST" in by_slot:
        return "ST"
    pair = [s for s in ("LST", "RST") if s in by_slot]
    if not pair:
        return None
    if t.striker == "default":
        return pair[0]
    return max(pair, key=lambda s: ((role_score_of(by_slot[s], "false_nine") or 0), -("LST", "RST").index(s)))


def slot_jobs(tactics: "Tactics", formation, assigned, thresholds=None) -> Dict[str, Dict]:
    """slot -> {"job", "label", "fit", "reason"} for every player with a non-default role (pitch view and preview)."""
    thresholds = thresholds or DEFAULT_FIT_THRESHOLDS
    t = tactics.for_formation(formation)
    by_slot = {a["slot"]: a["player"] for a in assigned}
    jobs: Dict[str, Dict] = {}

    def put(slot, role, label, fit):
        if slot in by_slot and role != "default":
            jobs.setdefault(slot, {"job": role, "label": label, "fit": fit,
                                   "reason": fit_reason(by_slot[slot], role)})

    for slot, role, side in (("LB", t.fullback_left, "Left-back"), ("RB", t.fullback_right, "Right-back")):
        if role != "default" and slot in by_slot:
            put(slot, role, f"{side}: {ROLE_WORD[role]}", role_fit(by_slot[slot], role, thresholds))
    for slot in CB_SLOTS:
        if slot not in by_slot:
            continue
        roles = [r for r in (t.cb_distribution,) if r != "default"]
        if t.cb_style == "stopper":
            roles.insert(0, "stopper")
        elif t.cb_style == "ball_playing":
            roles.insert(0, "ball_playing")
        if roles:
            role = roles[0]
            if role == "ball_playing":
                fit = fit_level(by_slot[slot].get("tech_score"), thresholds["tech_score"])
            else:
                fit = role_fit_of(by_slot[slot], role, thresholds)
            put(slot, role, "Centre-back: " + " + ".join(ROLE_WORD[r] for r in roles), fit)
    ten = the_ten(t, by_slot, thresholds)
    if ten:
        put(ten, t.cam_role, f"10: {ROLE_WORD[t.cam_role]}", role_fit_of(by_slot[ten], t.cam_role, thresholds))
    dm_roles = [r for r in (t.dm_marking, t.dm_passing) if r != "default"]
    if dm_roles:
        for slot in CM_SLOTS:
            if slot in by_slot and slot != ten:
                fits = [role_fit_of(by_slot[slot], r, thresholds) for r in dm_roles]
                put(slot, dm_roles[0], "6/8: " + " + ".join(ROLE_WORD[r] for r in dm_roles), _worst(fits))
    for side, style, width, word in (("L", t.winger_left, t.winger_left_width, "Left winger"),
                                     ("R", t.winger_right, t.winger_right_width, "Right winger")):
        slot = winger_slot(formation, side)
        roles = [r for r in (style, width) if r != "default"]
        if slot and roles:
            fits = [role_fit_of(by_slot[slot], r, thresholds) for r in roles] if slot in by_slot else []
            put(slot, roles[0], f"{word}: " + ", ".join(ROLE_WORD[r] for r in roles), _worst(fits))
    nine = the_nine(t, by_slot)
    if nine and t.striker != "default":
        put(nine, t.striker, "Striker: false 9", role_fit_of(by_slot[nine], "false_nine", thresholds))
    return jobs


def winger_actions(player: Dict, style: str, width: str, thresholds) -> Dict:
    """How a winger with a role uses the ball: action weights (role x what he is good at), success odds (his
    attributes) and the bonus when it works. Same numbers for the preview and the engine."""
    weights, success, scores = {}, {}, {}
    for action in ACTIONS:
        score = role_score_of(player, ACTION_ROLE_SCORE[action])
        score = 65.0 if score is None else float(score)
        scores[action] = round(score)
        w = 1.0
        if style != "default" and ACTION_ROLE_SCORE[action] == style:
            w *= ACTION_PREFERENCE
        w *= ACTION_WIDTH.get(width, {}).get(action, 1.0)
        w *= (max(score, 1.0) / 65.0) ** ACTION_SKILL_PULL
        weights[action] = round(w, 4)
        a, b = ACTION_SUCCESS[action]
        lo, hi = ACTION_SUCCESS_RANGE
        success[action] = round(min(hi, max(lo, a + b * (score - 65.0) / 30.0)), 4)
    return {"player": player.get("name"), "style": style, "width": width, "weights": weights, "success": success,
            "bonus": dict(ACTION_BONUS), "scores": scores}


def compute_effects(tactics: "Tactics", formation, assigned, thresholds=None, opp_style: str = "balanced",
                    opp_line: str = "medium") -> Effects:
    """Effects of one side's tactics. `assigned` is formation.assign(...) output (slots with players).
    `opp_line`: the opponent's defensive line (v6-C2: a long release works better against a high line)."""
    thresholds = thresholds or DEFAULT_FIT_THRESHOLDS
    t = tactics.for_formation(formation)
    eff = Effects()
    by_slot = {a["slot"]: a["player"] for a in assigned}
    cbs = [by_slot[s] for s in CB_SLOTS if s in by_slot]
    outfield = [a["player"] for a in assigned if a["role"] != "Goalkeeper"]

    choices = []    # (key, label, lane or None, fits)
    for side, lane, slot, role in (("left", "L", "LB", t.fullback_left), ("right", "R", "RB", t.fullback_right)):
        if role != "default" and slot in by_slot:
            player = by_slot[slot]
            choices.append((f"fb_{role}", f"{ROLE_LABEL[role]} ({side})", lane,
                            [role_fit(player, role, thresholds)], player))
    if t.cb_style != "default" and cbs:
        key = "ball_playing" if t.cb_style == "ball_playing" else "stopper"
        fits = (_fit_for(cbs, "tech_score", thresholds) if key == "ball_playing"
                else [role_fit_of(p, "stopper", thresholds) for p in cbs])                # A3: stopper's own fit
        choices.append((f"cb_{key}", "Ball-playing centre-backs" if key == "ball_playing" else "Stopper centre-backs",
                        None, fits, None))
    if t.defensive_line != "medium":
        score = "ath_score" if t.defensive_line == "high" else "def_score"
        choices.append((f"line_{t.defensive_line}", f"{t.defensive_line.capitalize()} defensive line", None,
                        _fit_for(cbs, score, thresholds) if cbs else [], None))
    if t.pressing != "medium":
        choices.append((f"press_{t.pressing}", f"{t.pressing.capitalize()} pressing", None,
                        _fit_for(outfield, "ath_score", thresholds) if t.pressing == "high" else [], None))
    # ---- v6-C2 roles ----
    if t.cb_distribution != "default" and cbs:
        choices.append((f"cb_{t.cb_distribution}", f"Centre-backs: {ROLE_WORD[t.cb_distribution]}", None,
                        [role_fit_of(p, t.cb_distribution, thresholds) for p in cbs], None))
    ten = the_ten(t, by_slot, thresholds)
    if ten:
        choices.append((f"cam_{t.cam_role}", f"Creative midfielder (10): {ROLE_WORD[t.cam_role]}", None,
                        [role_fit_of(by_slot[ten], t.cam_role, thresholds)], by_slot[ten]))
    sixes = [by_slot[s] for s in CM_SLOTS if s in by_slot and s != ten]
    for role in (t.dm_marking, t.dm_passing):
        if role != "default" and sixes:
            choices.append((f"dm_{role}", f"Defensive midfield (6/8): {ROLE_WORD[role]}", None,
                            [role_fit_of(p, role, thresholds) for p in sixes], sixes[0] if len(sixes) == 1 else None))
    for side, lane, style, width, word in (("left", "L", t.winger_left, t.winger_left_width, "Left winger"),
                                           ("right", "R", t.winger_right, t.winger_right_width, "Right winger")):
        slot = winger_slot(formation, lane)
        if slot is None or slot not in by_slot:
            continue
        player = by_slot[slot]
        for role in (style, width):
            if role != "default":
                choices.append((f"w_{role}", f"{word}: {ROLE_WORD[role]}", lane,
                                [role_fit_of(player, role, thresholds)], player))
        if style != "default" or width != "default":
            eff.actions[lane] = {**winger_actions(player, style, width, thresholds), "slot": slot}
    nine = the_nine(t, by_slot)
    if nine and t.striker == "false_nine":
        choices.append(("st_false_nine", "Striker: false 9", None,
                        [role_fit_of(by_slot[nine], "false_nine", thresholds)], by_slot[nine]))
        eff.box_presence = FALSE_NINE_BOX_PRESENCE

    for key, label, lane, fits, player in choices:
        b_share, r_share = _avg_shares(fits)
        why = []
        for choice, style, part, mult, reason in MATCHUPS:
            if choice == key and style == opp_style:
                if part == "benefit":
                    b_share *= mult
                else:
                    r_share *= mult
                why.append(f"{'+' if part == 'benefit' else '!'} {reason}")
        for choice, line, part, mult, reason in LINE_MATCHUPS:
            if choice == key and line == opp_line:
                if part == "benefit":
                    b_share *= mult
                else:
                    r_share *= mult
                why.append(f"{'+' if part == 'benefit' else '!'} {reason}")
        spec = EFFECTS[key]
        deltas = {}
        for part, share in (("benefit", b_share), ("risk", r_share)):
            for name, value in spec[part].items():
                deltas[name] = deltas.get(name, 0.0) + value * share
        _apply(eff, deltas, lane, key)
        fit = _worst(fits)
        if lane and fit == "poor":
            eff.mistakes[lane] = max(eff.mistakes[lane], POOR_FIT_EXTRA_MISTAKES)
            if player:
                eff.mistake_by.setdefault(lane, player.get("name"))
        eff.lines.append(_line(key, label, lane, deltas, fit, why, player))
    _interactions(eff, t, formation, by_slot)
    return eff


def _interactions(eff: Effects, t: "Tactics", formation, by_slot) -> None:
    """A2: pairs of roles that meet in the same space. Adds their effect and records them for the card and report."""
    def add(iid, lane=None, **words):
        spec = INTERACTIONS[iid]
        d = {k: v for k, v in spec.items() if k not in ("kind", "text")}
        if lane:
            if "lane_weight" in d:
                eff.lane_weight[lane] = max(0.2, eff.lane_weight[lane] * (1 + d["lane_weight"]))
            if "turnovers" in d:
                eff.turnovers[lane] = max(0.0, eff.turnovers[lane] + d["turnovers"])
            if "cross_success" in d and lane in eff.actions:
                eff.actions[lane]["cross_success_mod"] = d["cross_success"]
        eff.chance_mult *= 1 + d.get("chance", 0.0)
        eff.possession += d.get("possession", 0.0)
        if "centre_weight" in d:
            eff.lane_weight["C"] = max(0.2, eff.lane_weight["C"] * (1 + d["centre_weight"]))
        if "flank_weight" in d:
            for ln in ("L", "R"):
                eff.lane_weight[ln] = max(0.2, eff.lane_weight[ln] * (1 + d["flank_weight"]))
        if "centre_exposure" in d:
            eff.exposure["C"] = max(0.0, eff.exposure["C"] + d["centre_exposure"])
        if "centre_bonus" in d:
            eff.lane_bonus["C"] += d["centre_bonus"]
        tag = f"{'clash' if spec['kind'] == 'collision' else 'combo'}_{iid}" + (f"_{LANE_NAME[lane]}" if lane else "")
        eff.interactions.append({"id": iid, "kind": spec["kind"], "lane": lane, "tag": tag,
                                 "text": spec["text"].format(**words)})
        if lane and spec["kind"] == "collision":
            eff.tags[lane] = tag

    for lane, fb, width, fb_word, w_word in (("L", t.fullback_left, t.winger_left_width, "left-back", "left winger"),
                                             ("R", t.fullback_right, t.winger_right_width, "right-back", "right winger")):
        if winger_slot(formation, lane) is None:
            continue
        words = {"fb": fb_word, "w": w_word, "side": LANE_NAME[lane]}
        if fb == "overlapping" and width == "wide":
            add("overlap_wide", lane, **words)
        elif fb == "overlapping" and width == "narrow":
            add("overlap_narrow", lane, **words)
        elif fb == "underlapping" and width == "narrow":
            add("underlap_narrow", lane, **words)
    if "inverted" in (t.fullback_left, t.fullback_right) and t.striker == "false_nine":
        add("inverted_false9")
    if t.cb_distribution == "build_up" and t.dm_passing == "retain":
        add("buildup_retain")


def _apply(eff: Effects, d: Dict[str, float], lane: Optional[str], key: str) -> None:
    eff.chance_mult *= 1 + d.get("chance", 0.0)
    eff.resistance_mult *= 1 + d.get("resistance", 0.0)
    eff.foul_mult *= 1 + d.get("foul", 0.0)
    eff.possession += d.get("possession", 0.0)
    tag = TAGS.get(key, key) + (f"_{LANE_NAME[lane]}" if lane else "")
    if lane:
        eff.lane_weight[lane] = max(0.2, eff.lane_weight[lane] * (1 + d.get("lane_weight", 0.0)))
        eff.exposure[lane] = max(0.0, eff.exposure[lane] + d.get("exposure", 0.0))
        eff.tags[lane] = tag
    if "centre_weight" in d:
        eff.lane_weight["C"] = max(0.2, eff.lane_weight["C"] * (1 + d["centre_weight"])) if d["centre_weight"] < 0 \
            else eff.lane_weight["C"] * (1 + d["centre_weight"])
        eff.tags.setdefault("C", tag)
    if "flank_weight" in d:
        for ln in ("L", "R"):
            eff.lane_weight[ln] = max(0.2, eff.lane_weight[ln] * (1 + d["flank_weight"]))
            eff.tags.setdefault(ln, tag)
    if "centre_exposure" in d:
        eff.exposure["C"] = max(0.0, eff.exposure["C"] + d["centre_exposure"])
        if d["centre_exposure"] > 0:
            eff.tags.setdefault("C", tag)
    if "all_exposure" in d:
        for ln in LANE_NAME:
            eff.exposure[ln] = max(0.0, eff.exposure[ln] + d["all_exposure"])
            eff.tags.setdefault(ln, tag)


TAGS = {"fb_overlapping": "overlap", "fb_inverted": "inverted", "fb_stay_back_three": "back_three",
        "cb_ball_playing": "ball_playing_cbs", "cb_stopper": "stopper_cbs", "line_high": "high_line",
        "line_low": "low_line", "press_high": "high_press", "press_low": "low_press",
        # v6-C2
        "fb_underlapping": "underlap", "cb_build_up": "build_up_cbs", "cb_release_medium": "medium_release",
        "cb_clear_long": "long_clearances", "dm_zonal": "zonal_marking", "dm_man": "man_marking",
        "dm_vertical": "vertical_passing", "dm_retain": "ball_retention", "dm_long_ball": "long_balls",
        "cam_drift_wide": "drifting_ten", "cam_stay_central": "central_ten", "cam_free_roam": "roaming_ten",
        "cam_third_midfielder": "deep_ten", "w_dribble": "dribbling_winger", "w_early_cross": "early_crosses",
        "w_accurate_pass": "passing_winger", "w_wide": "wide_winger", "w_narrow": "narrow_winger",
        "st_false_nine": "false_nine"}


def _pct(x: float) -> str:
    return f"{'+' if x >= 0 else ''}{round(x * 100)}%"


def _line(key, label, lane, d, fit, why, player) -> Dict:
    parts_up, parts_down = [], []
    where = f" down the {LANE_NAME[lane]}" if lane else ""
    if d.get("lane_weight", 0) > 0:
        parts_up.append(f"{_pct(d['lane_weight'])} attacks{where}")
    if d.get("centre_weight", 0) > 0:
        parts_up.append(f"{_pct(d['centre_weight'])} attacks through the centre")
    if d.get("flank_weight", 0) > 0:
        parts_up.append(f"{_pct(d['flank_weight'])} attacks down both flanks")
    if d.get("chance", 0) > 0:
        parts_up.append(f"{_pct(d['chance'])} chances")
    if d.get("resistance", 0) > 0:
        parts_up.append(f"{_pct(d['resistance'])} defensive resistance")
    if round(d.get("possession", 0) * 100) > 0:
        parts_up.append(f"+{round(d['possession'] * 100)} possession")
    if d.get("foul", 0) < 0:
        parts_up.append(f"{_pct(d['foul'])} fouls")
    if d.get("exposure", 0) < 0:
        parts_up.append(f"{_pct(-d['exposure'])} safer{where}")
    if d.get("centre_exposure", 0) < 0:
        parts_up.append(f"{_pct(-d['centre_exposure'])} safer through the centre")
    if d.get("exposure", 0) > 0:
        parts_down.append(f"{_pct(d['exposure'])} counter risk{where}")
    if d.get("centre_exposure", 0) > 0:
        parts_down.append(f"{_pct(d['centre_exposure'])} counter risk through the centre")
    if d.get("all_exposure", 0) > 0:
        parts_down.append(f"{_pct(d['all_exposure'])} counter risk everywhere")
    if d.get("lane_weight", 0) < 0:
        parts_down.append(f"{_pct(d['lane_weight'])} attacks{where}")
    if d.get("centre_weight", 0) < 0:
        parts_down.append(f"{_pct(d['centre_weight'])} attacks through the centre")
    if d.get("flank_weight", 0) < 0:
        parts_down.append(f"{_pct(d['flank_weight'])} attacks down the flanks")
    if d.get("chance", 0) < 0:
        parts_down.append(f"{_pct(d['chance'])} chances")
    if d.get("foul", 0) > 0:
        parts_down.append(f"{_pct(d['foul'])} fouls")
    if round(d.get("possession", 0) * 100) < 0:
        parts_down.append(f"{round(d['possession'] * 100)} possession")
    fit_text = {"good": "Good", "ok": "OK", "poor": "Poor"}.get(fit or "", "")
    text = f"{label}: " + ", ".join(parts_up or ["no clear upside"])
    if parts_down:
        text += "; risk: " + ", ".join(parts_down)
    if fit_text:
        text += f" (fit: {fit_text}{', ' + player['name'] if player else ''})"
    if fit == "poor" and lane:
        text += f"; {round(POOR_FIT_EXTRA_MISTAKES * 100)}% of moves there break down"
    return {"key": key, "label": label, "lane": lane, "fit": fit, "text": text, "why": why,
            "upside": parts_up, "risk": parts_down}
