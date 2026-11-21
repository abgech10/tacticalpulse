"""
Football match simulation engine.

Stateless, deterministic for a given seed, and independent of Flask, the
database and any other web code. Usage:

    from backend.engine import simulate_match
    result = simulate_match(home_team_dict, away_team_dict, referee_dict, seed=12345)

The formulas, thresholds, weights and the order of random draws are the ones
from the Java simulator. The structure is a small `Match` class so each event
can be unit-tested with a scripted RNG.

Two rule profiles share this code (see EngineConfig):
  JAVA        the constants of the original Java simulator
  CALIBRATED  the same formulas with constants tuned so that a season of matches
              looks like real top-flight football (see backend/calibration.py),
              and goals / assists / fouls spread over the whole team

Differences from the engine as first supplied (all marked "FIX" below):
  * the tactical state is initialised from the starting lineups (Java had it
    before the first tactical event; the supplied engine started at 0.0)
  * a player who is sent off can no longer be injured / substituted afterwards
  * minutes_played is accrued once per exit (it was double counted)
  * MINUTE markers are only emitted when something is logged in that minute
  * FIX: the player who acts in an event is chosen when the event happens, not
    at kickoff. Before, a team whose designated midfielder was substituted could
    never attack again, which made the stronger side win far too often.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Tuple

ROLE_BONUS = {
    "Attacker": {"pass": 0.1, "shot": 0.2, "save": 0.0},
    "Midfielder": {"pass": 0.2, "shot": 0.1, "save": 0.0},
    "Defender": {"pass": 0.05, "shot": 0.05, "save": 0.0},
    "Goalkeeper": {"pass": 0.01, "shot": 0.0001, "save": 0.4},
}
VALID_ROLES = set(ROLE_BONUS)

@dataclass(frozen=True)
class EngineConfig:
    """Every tunable constant of the model in one place."""
    name: str
    attack_rate: float = 1.0          # x attack probability per minute (Java: avg attacker rating / 100)
    save_rate: float = 1.0            # x shot-at-goal probability per minute (Java: avg goalkeeper rating / 100)
    foul_rate: float = 1.0            # x foul-check probability per minute (Java: 1 - avg defender rating / 100)
    defender_divisor: float = 100.0   # defender resistance = avg defender rating / divisor
    shot_noise: float = 0.1           # goal randomness = (u - 0.5) * shot_noise   (Java: u * 0.1 - 0.05)
    shot_cap: float = 1.0             # Java caps shot quality at 1.0, which makes almost every attacker equal
    foul_threshold: float = 0.7       # severity above this is a foul
    yellow_threshold: float = 0.7     # severity above this is a yellow card
    red_threshold: float = 1.2        # severity above this is a straight red card
    spread_actions: bool = False      # False: first eligible player of the role acts (Java)
                                      # True:  any eligible player can act, weighted by role and rating
    wide_when_unsaved: bool = False   # an unsaved SAVE-event shot is counted as off target ("just wide")
    aggressive_foul_weight: float = 1.6   # spread_actions: aggressive players are picked more often for fouls
    booked_foul_weight: float = 1.0       # spread_actions: a booked player fouls this much less (plays carefully)


JAVA = EngineConfig(name="java")

# Tuned with backend/calibration.py (coordinate descent, 400 same-league fixtures) against
# approximate top-league averages per match: 2.7 goals, ~8.5 shots on target, ~22 fouls,
# ~4 yellow cards, ~0.15 red cards, ~7.5% of matches 0-0, and a top-3 club beating a
# bottom-3 club of its league ~72% of the time. Validated on a separate fixture set.
CALIBRATED = EngineConfig(
    name="calibrated",
    attack_rate=1.5543, save_rate=0.7522, foul_rate=0.5277,
    defender_divisor=5.9007, shot_noise=0.8993, shot_cap=1.5,
    foul_threshold=0.47, yellow_threshold=0.74, red_threshold=0.88,
    spread_actions=True, wide_when_unsaved=True,
    aggressive_foul_weight=2.446, booked_foul_weight=0.0938,
)

PROFILES = {"java": JAVA, "calibrated": CALIBRATED}

# Tactics in the engine (Sprint 5). GUESS values, tuned in the balance lab (Slice 3).
LANE_BASE = {"L": 1.0, "C": 1.2, "R": 1.0}   # where attacking moves go with neutral tactics
LANE_QUALITY = 0.20        # GUESS (lab, was 0.12): chance bonus per +100% lane weight (an overloaded flank is more dangerous)
COUNTER_RATE = 0.055       # GUESS (tuned in the balance lab, was 0.08): counter-attack chance per minute per 1.0 of exposure
COUNTER_MAX_PER_MINUTE = 0.10   # GUESS (lab): stacked risks stop compounding beyond this
COUNTER_BONUS = 0.15       # GUESS: a counter-attack chance is better than a normal one (fewer defenders back)

# Decision momentum (v6, Layer 2): a good mid-match call lifts the team briefly, a poor one deflates it.
# A game mechanic (confidence), not a claim of realism.
DECISION_MOMENTUM_ENABLED = True
MOMENTUM_STRENGTH = 0.22   # GUESS: a good call +22% (a poor call -22%); tuned with tools/verification/mom2.py
MOMENTUM_MINUTES = 12      # GUESS: how long it lasts after the decision
MOMENTUM_BOTH_WAYS = True  # a good call also makes the opponent create fewer chances (a poor call: more)
MOMENTUM_MAX = MOMENTUM_STRENGTH   # cap on the total at any minute

# Relative chance that a player of each role takes part, before the rating factor (CALIBRATED only).
SCORER_WEIGHT = {"Attacker": 1.0, "Midfielder": 0.45, "Defender": 0.12, "Goalkeeper": 0.0}
ASSIST_WEIGHT = {"Midfielder": 1.0, "Attacker": 0.6, "Defender": 0.35, "Goalkeeper": 0.02}
FOUL_WEIGHT = {"Defender": 1.0, "Midfielder": 0.7, "Attacker": 0.35, "Goalkeeper": 0.05}

LANE_NAMES = {"L": "left", "C": "centre", "R": "right"}

REFEREE_PRESETS = {
    "strict": (8.0, False),
    "balanced": (6.0, True),
    "lenient": (3.0, True),
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
class Player:
    def __init__(self, name: str, age: int, nationality: str, role: str, rating: float,
                 stamina: float, aggression: bool, injury_prone: bool, conduct: bool,
                 is_starter: bool, shirt_number: int):
        if int(age) < 16:
            raise ValueError(f"Player {name} age ({age}) must be >= 16")
        if role not in VALID_ROLES:
            raise ValueError(f"Player {name} has invalid role: {role}")
        self.name = str(name)
        self.age = int(age)
        self.nationality = str(nationality)
        self.role = str(role)
        self.rating = max(0.0, min(10.0, float(rating)))
        self.stamina = max(0.0, min(10.0, float(stamina)))
        self.aggression = bool(aggression)
        self.injury_prone = bool(injury_prone)
        self.conduct = bool(conduct)
        self.is_starter = bool(is_starter)
        self.shirt_number = int(shirt_number)
        # match state
        self.on_pitch = False
        self.red_carded = False
        self.injured = False
        self.substituted_out = False
        self.yellow_cards = 0
        self.fouls_committed = 0
        self.goals = 0
        self.assists = 0
        self.shots = 0
        self.shots_on_target = 0
        self.saves = 0
        self.minutes_played = 0
        self.entered_minute = 0
        # tactics (Sprint 5): set by parse_player when the data has them
        self.positions = None
        self.ath_score = None
        self.tech_score = None
        self.def_score = None
        self.attrs = None
        self.slot = None
        self.lane = "C"


class Team:
    def __init__(self, name: str, formation, starters: List[Player], bench: List[Player],
                 league_strength: float = 7.0, coach_rating: float = 7.0):
        if len(starters) < 11:
            raise ValueError(f"Team {name} requires at least 11 starters, got {len(starters)}")
        if len(formation) != 3 or any(int(x) < 0 for x in formation):
            raise ValueError(f"Formation must be 3 non-negative integers: {formation}")
        self.name = str(name)
        self.league_strength = float(league_strength)
        self.coach_rating = max(0.0, min(10.0, float(coach_rating)))
        self.formation = (int(formation[0]), int(formation[1]), int(formation[2]))
        self.score = 0
        self.substitution_count = 0
        self.starters: List[Player] = list(starters)
        self.bench: List[Player] = list(bench)


class Referee:
    def __init__(self, rating: float = 6.0, patience: bool = True):
        self.rating = max(0.0, min(10.0, float(rating)))
        self.patience = bool(patience)
        self.bias_strength = 1.0 - min(1.0, max(0.0, self.rating / 10.0))


# ---------------------------------------------------------------------------
# Team helpers
# ---------------------------------------------------------------------------
def eligible(p: Player) -> bool:
    return p.on_pitch and not p.red_carded and not p.injured and not p.substituted_out


def players_by_role(team: Team, role: str) -> List[Player]:
    return [p for p in team.starters if p.role == role and eligible(p)]


def avg_rating(team: Team, role: str) -> Optional[float]:
    active = players_by_role(team, role)
    if not active:
        return None
    return sum(p.rating for p in active) / len(active)


def formation_players(team: Team) -> Dict[str, List[Player]]:
    n_def, n_mid, n_att = team.formation
    return {
        "Defender": sorted(players_by_role(team, "Defender"), key=lambda p: p.rating, reverse=True)[:n_def],
        "Midfielder": sorted(players_by_role(team, "Midfielder"), key=lambda p: p.rating, reverse=True)[:n_mid],
        "Attacker": sorted(players_by_role(team, "Attacker"), key=lambda p: p.rating, reverse=True)[:n_att],
    }


def bench_by_role(team: Team, role: str) -> List[Player]:
    return sorted([p for p in team.bench if p.role == role and not p.substituted_out],
                  key=lambda p: p.rating, reverse=True)


def kickoff(team: Team) -> None:
    for p in team.starters:
        p.on_pitch = True
        p.entered_minute = 0


def leave_pitch(player: Player, minute: int) -> None:
    """FIX: only accrues minutes if the player is actually on the pitch, so
    leaving twice (e.g. injured and then replaced) is not double counted."""
    if player.on_pitch:
        player.minutes_played += max(0, minute - player.entered_minute)
        player.on_pitch = False


def substitute(team: Team, outgoing: Player, incoming: Player, minute: int) -> bool:
    if outgoing.red_carded:          # a sent-off player is never replaced
        return False
    idx = next((i for i, p in enumerate(team.starters) if p is outgoing), -1)
    if idx == -1:
        return False
    team.starters[idx] = incoming
    incoming.slot, incoming.lane = outgoing.slot, outgoing.lane
    if incoming in team.bench:
        team.bench.remove(incoming)
    team.bench.append(outgoing)
    team.substitution_count += 1
    leave_pitch(outgoing, minute)
    outgoing.substituted_out = True
    incoming.on_pitch = True
    incoming.entered_minute = minute
    return True


# ---------------------------------------------------------------------------
# Evaluators (pure functions)
# ---------------------------------------------------------------------------
def pass_quality(passer: Player, receiver: Player) -> float:
    avg = (passer.rating + receiver.rating) / 2.0
    return min(1.0, min(1.0, avg / 10.0) + ROLE_BONUS[passer.role]["pass"])


def shot_quality(scorer: Player, assister: Optional[Player], cap: float = 1.0) -> float:
    base = min(1.0, scorer.rating / 10.0)
    if assister is not None:
        base += pass_quality(assister, scorer) * 0.2
    return min(cap, base + ROLE_BONUS[scorer.role]["shot"])


def save_chance(goalkeeper: Player, defender_support: float) -> float:
    return min(1.0, goalkeeper.rating / 10.0) + defender_support


def foul_severity(player: Player, referee: Referee, referee_mood: float) -> float:
    aggression_factor = 0.4 if player.aggression else 0.0
    conduct_factor = 0.0 if player.conduct else 0.3
    behavior = 0.3 * (aggression_factor + conduct_factor)
    base_strictness = 0.2 if referee.patience else 0.4
    referee_factor = 0.4 * base_strictness + 0.6 * referee_mood
    return behavior + referee_factor


def injury_happens(player: Player, severity: float, rng) -> bool:
    if not player.injury_prone:
        return False                                   # no random draw
    chance = 0.1 + severity * 0.3 + rng.random() * 0.2
    return chance > 0.5


def decide_card(severity: float, cfg: EngineConfig = JAVA) -> Optional[str]:
    if severity > cfg.red_threshold:
        return "RED"
    if severity > cfg.yellow_threshold:
        return "YELLOW"
    return None


def tactical_eval(home: Team, away: Team) -> Tuple[float, float]:
    home_adv = away_adv = 0.0
    hm, am = home.league_strength, away.league_strength
    hf, af = home.formation, away.formation
    zones = [
        (hf[0], af[2], "Defender", "Attacker"),
        (hf[1], af[1], "Midfielder", "Midfielder"),
        (hf[2], af[0], "Attacker", "Defender"),
    ]
    for home_count, away_count, home_role, away_role in zones:
        h = (avg_rating(home, home_role) or 0.0) * hm
        a = (avg_rating(away, away_role) or 0.0) * am
        home_adv += home_count * h
        away_adv += away_count * a
    return home_adv, away_adv


def tactical_boost(team_is_home: bool, home_adv: float, away_adv: float) -> float:
    total = home_adv + away_adv
    if total == 0:
        return 0.0
    own, other = (home_adv, away_adv) if team_is_home else (away_adv, home_adv)
    return (own - other) / total * 0.2


def sub_allowed(minute: int, team: Team) -> bool:
    return minute > 45 and team.substitution_count < 5


def at_disadvantage(is_home: bool, home_adv: float, away_adv: float) -> bool:
    return home_adv < away_adv if is_home else away_adv < home_adv


def wants_sub(home_adv: float, away_adv: float, coach_rating: float, rng) -> bool:
    diff = abs(home_adv - away_adv)
    return (0.3 + diff * 0.5 + (coach_rating / 10.0) * 0.2 + rng.random() * 0.1) > 0.6


def substitution_pair(team: Team) -> Optional[Tuple[Player, Player]]:
    for role, players in formation_players(team).items():
        worst: Optional[Player] = None
        worst_score = float("inf")
        for p in players:
            score = p.rating * 0.6 + p.stamina * 0.4
            if score < worst_score:                    # strict <, first wins ties
                worst, worst_score = p, score
        if worst is not None:
            bench = bench_by_role(team, role)
            if bench:
                return worst, bench[0]
    return None


def injury_replacement(team: Team, injured: Player) -> Optional[Player]:
    bench = bench_by_role(team, injured.role)
    return bench[0] if bench else None


def var_allows(referee: Referee, rng) -> bool:
    roll = rng.random()
    if roll < 0.5:
        return roll >= referee.bias_strength * 0.5
    return True


def first_by_role(team: Team, role: str) -> Optional[Player]:
    return next((p for p in team.starters if p.role == role), None)


def first_eligible(team: Team, role: str) -> Optional[Player]:
    """The player now holding the role: a substitute takes the replaced player's slot."""
    return next((p for p in team.starters if p.role == role and eligible(p)), None)


def weighted_pick(players: List[Player], weight_of, rng) -> Optional[Player]:
    weights = [max(0.0, weight_of(p)) for p in players]
    total = sum(weights)
    if total <= 0:
        return None
    target = rng.random() * total
    for p, w in zip(players, weights):
        target -= w
        if target < 0:
            return p
    return players[-1]


def on_pitch(team: Team) -> List[Player]:
    return [p for p in team.starters if eligible(p)]


# ---------------------------------------------------------------------------
# The match
# ---------------------------------------------------------------------------
class Match:
    """One match. Advances minute by minute (step_minute / run_until) so a manager can change
    tactics between minutes; run() plays the whole match at once. The same seed, tactics and
    decisions always give the same match, and a decision at minute m cannot change minutes <= m."""
    MINUTES = 90

    def __init__(self, home: Team, away: Team, referee: Referee, seed: Optional[int] = None,
                 config: EngineConfig = None, home_tactics=None, away_tactics=None, fit_thresholds=None,
                 quiet: bool = False):
        self.quiet = quiet          # fast path for projections: no commentary is built (scores are identical)
        if seed is None:
            seed = random.SystemRandom().randint(1, 10_000_000)
        self.seed = int(seed)
        self.cfg = config or CALIBRATED
        self.rng = random.Random(self.seed)           # the ONLY source of randomness
        self.home, self.away, self.referee = home, away, referee
        self.stoppage = 0
        self.referee_mood = 0.0
        self.possession: Dict[Team, float] = {home: 0.5, away: 0.5}
        self.home_adv = 0.0
        self.away_adv = 0.0
        self.events: List[Dict[str, Any]] = []
        self.timeline: Dict[int, List[Dict[str, Any]]] = {m: [] for m in range(1, self.MINUTES + 1)}
        self._last_marker = 0
        self._ran = False
        self._started = False
        self.minute = 0                                # last minute fully played
        from backend.tactics import Tactics            # local import keeps the engine importable on its own
        self.tactics = {home: (home_tactics or Tactics()).for_formation(home.formation),
                        away: (away_tactics or Tactics()).for_formation(away.formation)}
        self.decisions: List[Dict[str, Any]] = []      # applied mid-match changes, in order
        self.fit_thresholds = fit_thresholds
        self.effects: Dict[Team, Any] = {}
        self.styles: Dict[Team, str] = {}
        self.momentum: Dict[Team, List[tuple]] = {home: [], away: []}   # (first minute, last minute, value)
        self._kickoff_avg: Dict[Team, Dict[str, Optional[float]]] = {}

    # -- helpers -----------------------------------------------------------
    def key(self, team: Team) -> str:
        return "home" if team is self.home else "away"

    def other(self, team: Team) -> Team:
        return self.away if team is self.home else self.home

    def emit(self, minute: int, etype: str, text: str, team: Optional[Team] = None,
             player: Optional[Player] = None, **extra: Any) -> None:
        if self.quiet:
            return
        # FIX: a MINUTE marker is emitted lazily, right before the first logged
        # event of a minute (no empty separators for silent events).
        if etype != "MINUTE" and minute != self._last_marker:
            self._last_marker = minute
            self.events.append({"minute": minute, "type": "MINUTE", "text": f"Minute {minute}",
                                "score": {"home": self.home.score, "away": self.away.score}})
        ev: Dict[str, Any] = {"minute": minute, "type": etype, "text": text,
                              "score": {"home": self.home.score, "away": self.away.score}}
        if team is not None:
            ev["team"] = self.key(team)
        if player is not None:
            ev["player"] = player.name
        ev.update(extra)
        self.events.append(ev)

    def boost_possession(self, stronger: Team) -> None:
        other = self.other(stronger)
        self.possession[stronger] = min(1.0, self.possession[stronger] + 0.02)
        self.possession[other] = max(0.0, self.possession[other] - 0.02)

    def send_off(self, player: Player, minute: int) -> None:
        leave_pitch(player, minute)
        player.red_carded = True

    # -- who acts (FIX: chosen when the event happens) ----------------------
    def pick_attackers(self, team: Team) -> Tuple[Optional[Player], Optional[Player]]:
        """(assister, scorer) for an attacking move."""
        if not self.cfg.spread_actions:
            return first_eligible(team, "Midfielder"), first_eligible(team, "Attacker")
        players = on_pitch(team)
        scorer = weighted_pick(players, lambda p: SCORER_WEIGHT[p.role] * (p.rating / 10) ** 2, self.rng)
        if scorer is None:
            return None, None
        others = [p for p in players if p is not scorer]
        assister = weighted_pick(others, lambda p: ASSIST_WEIGHT[p.role] * (p.rating / 10) ** 2, self.rng)
        return assister, scorer

    def pick_shooter(self, team: Team) -> Optional[Player]:
        if not self.cfg.spread_actions:
            return first_eligible(team, "Attacker")
        return weighted_pick(on_pitch(team), lambda p: SCORER_WEIGHT[p.role] * (p.rating / 10) ** 2, self.rng)

    def pick_fouler(self, team: Team) -> Optional[Player]:
        if not self.cfg.spread_actions:
            return first_eligible(team, "Defender")
        c = self.cfg
        return weighted_pick(on_pitch(team), lambda p: FOUL_WEIGHT[p.role]
                             * (c.aggressive_foul_weight if p.aggression else 1.0)
                             * (c.booked_foul_weight if p.yellow_cards else 1.0), self.rng)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.stoppage = self.rng.randint(1, 9)         # first draw of the match
        kickoff(self.home)
        kickoff(self.away)
        self.referee_mood = self.rng.random()          # informational only
        # FIX: Java had a tactical state before the first checkpoint; start from
        # the starting lineups instead of 0.0 so minutes 1-14 get a boost too.
        self.home_adv, self.away_adv = tactical_eval(self.home, self.away)
        # The per-minute event rates use the kickoff lineups (as the Java's up-front schedule did).
        self._kickoff_avg = {t: {r: avg_rating(t, r) for r in ("Attacker", "Goalkeeper", "Defender")}
                             for t in (self.home, self.away)}
        from backend import formation as F
        for team in (self.home, self.away):
            if not all(p.slot for p in team.starters):
                for a in F.assign(team.formation, [_view(p) for p in team.starters]):
                    a["player"]["obj"].slot, a["player"]["obj"].lane = a["slot"], a["lane"]
        self.refresh_effects()

    # -- tactics ------------------------------------------------------------
    def assigned(self, team: Team) -> List[Dict[str, Any]]:
        return [{"slot": p.slot, "lane": p.lane, "role": p.role, "player": _view(p)}
                for p in team.starters if eligible(p) and p.slot]

    def pace(self, team: Team, lane: Optional[str] = None) -> Optional[float]:
        vals = [p.ath_score for p in team.starters if eligible(p) and p.ath_score is not None
                and p.role in ("Attacker", "Midfielder") and (lane is None or p.lane == lane)
                and (lane is not None or p.role == "Attacker")]
        return sum(vals) / len(vals) if vals else None

    def refresh_effects(self) -> None:
        from backend.tactics import compute_effects, opponent_style
        for team in (self.home, self.away):
            self.styles[team] = opponent_style(self.tactics[team], self.pace(team))
        for team in (self.home, self.away):
            self.effects[team] = compute_effects(self.tactics[team], team.formation, self.assigned(team),
                                                 self.fit_thresholds, self.styles[self.other(team)],
                                                 self.tactics[self.other(team)].defensive_line)

    def schedule_minute(self, minute: int) -> None:
        """Roll the three event checks for one minute (same rules as the old up-front schedule)."""
        c = self.cfg
        slot = self.timeline[minute]
        if minute % 15 == 0:
            slot.append({"type": "TACTICAL", "minute": minute})
        current = self.home if minute % 2 == 0 else self.away
        opponent = self.other(current)
        has_mid = first_by_role(current, "Midfielder") is not None
        has_att = first_by_role(current, "Attacker") is not None
        has_gk = first_by_role(opponent, "Goalkeeper") is not None
        has_def = first_by_role(current, "Defender") is not None

        a = self._kickoff_avg[current]["Attacker"]
        g = self._kickoff_avg[opponent]["Goalkeeper"]
        d = self._kickoff_avg[current]["Defender"]
        if a is None or g is None or d is None:
            slot.append({"type": "SCHEDULING_ERROR", "minute": minute, "team": current})
            return

        eff = self.effects[current]
        momentum = self.momentum_at(current, minute)
        if MOMENTUM_BOTH_WAYS:
            momentum -= self.momentum_at(opponent, minute)          # the other side's confidence shrinks our chances
        attack_prob = min(1.0, max(0.0, a / 100.0 * c.attack_rate * eff.chance_mult * (1 + momentum)))
        defense_prob = min(1.0, g / 100.0 * c.save_rate)
        foul_prob = min(1.0, (1.0 - d / 100.0) * c.foul_rate * eff.foul_mult)
        if self.rng.random() < attack_prob and has_mid and has_att:
            slot.append({"type": "ASSIST", "minute": minute, "attacking_team": current, "defending_team": opponent})
        if self.rng.random() < defense_prob and has_gk and has_att:
            slot.append({"type": "SAVE", "minute": minute, "attacking_team": current, "defending_team": opponent})
        if self.rng.random() < foul_prob and has_def:
            slot.append({"type": "FOUL", "minute": minute, "team": current})
        # Counter-attack: only when the side on the ball has left space (neutral tactics: never).
        lanes = {ln: x * self._pace_factor(opponent, ln) for ln, x in eff.exposure.items() if x > 0}
        p_counter = min(COUNTER_MAX_PER_MINUTE, COUNTER_RATE * sum(lanes.values()))
        if p_counter > 0 and self.rng.random() < p_counter:
            lane = self._pick_lane(lanes)
            slot.append({"type": "COUNTER", "minute": minute, "countering_team": opponent,
                         "exposed_team": current, "lane": lane})

    def process_minute(self, minute: int) -> None:
        handlers = {
            "SCHEDULING_ERROR": self._on_scheduling_error,
            "TACTICAL": self._on_tactical,
            "ASSIST": self._on_assist,
            "SAVE": self._on_save,
            "FOUL": self._on_foul,
            "SUBSTITUTE": self._on_substitute,
            "COUNTER": self._on_counter,
        }
        slot = self.timeline[minute]
        i = 0
        while i < len(slot):                           # the list grows after a TACTICAL event
            handlers[slot[i]["type"]](slot[i])
            i += 1

    @property
    def finished(self) -> bool:
        return self.minute >= self.MINUTES

    def step_minute(self) -> List[Dict[str, Any]]:
        """Play the next minute; returns the events logged in it."""
        if self.finished:
            raise RuntimeError("The match is over")
        self.start()
        first = len(self.events)
        m = self.minute + 1
        self.schedule_minute(m)
        self.process_minute(m)
        self.minute = m
        if m == self.MINUTES:
            self.finish()
        return self.events[first:]

    def run_until(self, minute: int) -> None:
        self.start()
        while self.minute < min(minute, self.MINUTES):
            self.step_minute()

    def momentum_at(self, team: Team, minute: int) -> float:
        total = sum(v for first, last, v in self.momentum[team] if first <= minute <= last)
        cap = MOMENTUM_STRENGTH
        return max(-cap, min(cap, total))

    def apply_decision(self, minute: int, side: str, change: Dict[str, Any]) -> None:
        """A mid-match change by one side, applied after `minute` has been played."""
        if not self._started or self.minute != minute:
            raise ValueError(f"Decisions apply between minutes: the match is at {self.minute}, not {minute}")
        if self.finished:
            raise ValueError("The match is over")
        from backend.tactics import Tactics
        team = self.home if side == "home" else self.away
        if "tactics" in change:
            self.tactics[team] = Tactics.from_dict(change["tactics"]).for_formation(team.formation)
        if "substitution" in change:
            self._decided_substitution(minute, team, change["substitution"])
        if change.get("momentum") and DECISION_MOMENTUM_ENABLED:
            value = max(-MOMENTUM_STRENGTH, min(MOMENTUM_STRENGTH, float(change["momentum"])))
            self.momentum[team].append((minute + 1, minute + MOMENTUM_MINUTES, value))
        self.decisions.append({"minute": minute, "side": side, "change": change})
        self.refresh_effects()

    def _decided_substitution(self, minute: int, team: Team, sub: Dict[str, str]) -> None:
        """A coach's substitution: same rules as the engine's own (limit, eligibility, no sent-off player)."""
        out_p = next((p for p in team.starters if p.name == sub.get("out") and eligible(p)), None)
        in_p = next((p for p in team.bench if p.name == sub.get("in") and not p.substituted_out
                     and not p.red_carded and not p.injured), None)
        if out_p is None or in_p is None:
            raise ValueError("That substitution is not possible now")
        if team.substitution_count >= 5:
            raise ValueError("No substitutions left")
        if substitute(team, out_p, in_p, minute):
            self.emit(minute, "SUBSTITUTION", f"Coach's change for {team.name}: {in_p.name} comes on for {out_p.name}",
                      team, in_p, player_in=in_p.name, player_out=out_p.name, decision=True)

    def finish(self) -> None:
        self.emit(90, "FULL_TIME", "Full Time! Match concluded (90 mins).")
        self.emit(90, "STOPPAGE", f"{self.stoppage} minutes of stoppage time indicated.")
        for team in (self.home, self.away):
            for p in team.starters:
                leave_pitch(p, 90)

    def run(self) -> Dict[str, Any]:
        if self._ran:
            raise RuntimeError("A Match can only be run once")
        self._ran = True
        self.run_until(self.MINUTES)
        return self.result()

    # -- scheduled events --------------------------------------------------
    def _on_scheduling_error(self, ev):
        t = ev["team"]
        self.emit(ev["minute"], "SCHEDULING_ERROR",
                  f"Scheduling error: insufficient role players for {t.name}", t)

    def _on_tactical(self, ev):
        m = ev["minute"]
        self.home_adv, self.away_adv = tactical_eval(self.home, self.away)   # live recompute
        if self.home_adv > self.away_adv:
            self.emit(m, "TACTICAL", f"{self.home.name} has tactical superiority", self.home)
            self.boost_possession(self.home)
        elif self.away_adv > self.home_adv:
            self.emit(m, "TACTICAL", f"{self.away.name} has tactical superiority", self.away)
            self.boost_possession(self.away)
        else:
            self.emit(m, "TACTICAL", "Both teams are tactically balanced")
        shift = self.effects[self.home].possession - self.effects[self.away].possession
        if shift:
            self.possession[self.home] = min(1.0, max(0.0, self.possession[self.home] + shift))
            self.possession[self.away] = min(1.0, max(0.0, self.possession[self.away] - shift))
        self.emit(m, "TACTICAL",
                  f"Possession: {self.home.name} {self.possession[self.home] * 100:.1f}% - "
                  f"{self.possession[self.away] * 100:.1f}% {self.away.name}")
        self.timeline[m].append({"type": "SUBSTITUTE", "minute": m, "team": self.home, "is_home": True})
        self.timeline[m].append({"type": "SUBSTITUTE", "minute": m, "team": self.away, "is_home": False})

    def _pick_lane(self, weights: Dict[str, float]) -> str:
        total = sum(weights.values())
        target = self.rng.random() * total
        for lane, w in weights.items():
            target -= w
            if target < 0:
                return lane
        return list(weights)[-1]

    def _pace_factor(self, team: Team, lane: str) -> float:
        pace = self.pace(team, lane)
        return 1.0 if pace is None else min(1.5, max(0.6, pace / 70.0))

    def _on_assist(self, ev):
        team, m = ev["attacking_team"], ev["minute"]
        eff = self.effects[team]
        lane = self._pick_lane({ln: LANE_BASE[ln] * eff.lane_weight[ln] for ln in LANE_BASE})
        tag = eff.tags.get(lane) if eff.lane_weight[lane] != 1.0 else None
        if eff.mistakes[lane] > 0 and self.rng.random() < eff.mistakes[lane]:
            who = getattr(eff, "mistake_by", {}).get(lane)
            culprit = (next((p for p in team.starters if eligible(p) and p.name == who), None) if who else None) \
                or next((p for p in team.starters if eligible(p) and p.lane == lane and p.role == "Defender"), None)
            name = culprit.name if culprit else "The full-back"
            self.emit(m, "ASSIST_FAIL", f"{name} loses the ball pushing forward - the role doesn't suit him",
                      team, culprit, lane=lane, tactic=f"poor_fit_{lane}")
            return
        where = {"L": "left", "C": "middle", "R": "right"}[lane]
        # v6-C2 (A2): two roles in the same lane get in each other's way (only when such a pair is chosen)
        if eff.turnovers[lane] > 0 and self.rng.random() < eff.turnovers[lane]:
            clash = next((i for i in eff.interactions if i["lane"] == lane and i["kind"] == "collision"), None)
            fb = next((p for p in team.starters if eligible(p) and p.lane == lane and p.role == "Defender"), None)
            self.emit(m, "ASSIST_FAIL", f"{fb.name if fb else 'The full-back'} and the winger run into the same space "
                      f"on the {where} - the move breaks down", team, fb, lane=lane,
                      tactic=clash["tag"] if clash else f"clash_{lane}")
            return
        bonus = LANE_QUALITY * (eff.lane_weight[lane] - 1.0) + eff.lane_bonus[lane]
        action = None
        prof = eff.actions.get(lane)
        winger = None
        if prof is not None:
            # v6-C2 (A1): a winger with a role picks an action by probability (role x his strengths) and his
            # attributes decide whether it works. Options, not commands.
            winger = next((p for p in team.starters if eligible(p) and p.slot == prof["slot"]), None)
        if winger is not None:
            action = self._pick_lane(prof["weights"])
            p_ok = prof["success"][action] + (prof.get("cross_success_mod", 0.0) if action == "cross" else 0.0)
            if self.rng.random() >= p_ok:
                text = {"dribble": f"{winger.name} takes on his man down the {where} and loses the ball",
                        "cross": f"{winger.name}'s cross from the {where} is cut out",
                        "pass": f"{winger.name}'s pass down the {where} is intercepted"}[action]
                self.emit(m, "ASSIST_FAIL", text, team, winger, lane=lane, tactic=f"winger_{action}_{LANE_NAMES[lane]}",
                          action=action, action_ok=False)
                return
            bonus += prof["bonus"][action] * (eff.box_presence if action == "cross" else 1.0)
            tag = tag or f"winger_{action}_{LANE_NAMES[lane]}"
        assister, scorer = self.pick_attackers(team)
        if assister is not None and scorer is not None:
            if action in ("cross", "pass") and winger is not None and winger is not scorer:
                assister = winger                                   # the winger delivers it
            self.attempt_assist(m, assister, scorer, team, ev["defending_team"], lane=lane, bonus=bonus, tag=tag,
                                action=action)

    def _on_counter(self, ev):
        team, exposed, lane, m = ev["countering_team"], ev["exposed_team"], ev["lane"], ev["minute"]
        runners = [p for p in on_pitch(team) if p.role in ("Attacker", "Midfielder")]
        scorer = weighted_pick(runners, lambda p: SCORER_WEIGHT[p.role] * (((p.ath_score or 70) / 70) ** 2)
                               * (2.0 if p.lane == lane else 1.0), self.rng)
        if scorer is None:
            return
        tag = self.effects[exposed].tags.get(lane)
        where = {"L": "left", "C": "middle", "R": "right"}[lane]
        self.emit(m, "COUNTER", f"Counter-attack! {scorer.name} breaks down the {where} into the space left behind",
                  team, scorer, lane=lane, tactic=tag, exposed=self.key(exposed))
        self._resolve_goal(m, scorer, team, exposed, None, bonus=COUNTER_BONUS, tag=tag, lane=lane, counter=True)

    def _on_save(self, ev):
        gk = first_eligible(ev["defending_team"], "Goalkeeper")
        shooter = self.pick_shooter(ev["attacking_team"])
        if gk is not None and shooter is not None:
            self.attempt_save(ev["minute"], gk, shooter, ev["defending_team"], ev["attacking_team"])

    def _on_foul(self, ev):
        offender = self.pick_fouler(ev["team"])
        if offender is not None:
            self.check_foul(ev["minute"], offender, ev["team"])

    # -- event resolution (actors already chosen) --------------------------
    def attempt_assist(self, m, assister, scorer, att, dfn, lane=None, bonus=0.0, tag=None, action=None):
        if not (eligible(assister) and eligible(scorer)):
            return
        extra = {k: v for k, v in (("lane", lane), ("tactic", tag)) if v}
        if action:
            extra.update(action=action, action_ok=True)
        pq = pass_quality(assister, scorer)
        roll = self.rng.random()
        if pq > 0.7 and roll > 0.3:
            self.emit(m, "ASSIST", f"{assister.name} delivers a great pass to {scorer.name}", att, assister, **extra)
            self._resolve_goal(m, scorer, att, dfn, assister, bonus=bonus, tag=tag, lane=lane)
        else:
            self.emit(m, "ASSIST_FAIL", f"Incomplete attacking move by {att.name}", att, assister, **extra)

    def _resolve_goal(self, m, scorer, scoring_team, defending_team, assister, bonus=0.0, tag=None, lane=None,
                      counter=False):
        if not eligible(scorer) or (assister is not None and not eligible(assister)):
            return
        extra = {k: v for k, v in (("lane", lane), ("tactic", tag), ("counter", counter)) if v}
        sq = shot_quality(scorer, assister, self.cfg.shot_cap)
        mid = (avg_rating(scoring_team, "Midfielder") or 0.0) / 100.0
        dfn = (avg_rating(defending_team, "Defender") or 0.0) / self.cfg.defender_divisor
        if self.effects:
            dfn *= self.effects[defending_team].resistance_mult
        boost = tactical_boost(scoring_team is self.home, self.home_adv, self.away_adv)
        rand = (self.rng.random() - 0.5) * self.cfg.shot_noise          # Java: u * 0.1 - 0.05
        goal_scored = (sq + mid + boost + bonus + rand) > dfn
        scorer.shots += 1
        if not goal_scored:
            self.emit(m, "MISSED_CHANCE", f"{scorer.name} misses a clear goal-scoring opportunity",
                      scoring_team, scorer, **extra)
            return
        scorer.shots_on_target += 1
        if var_allows(self.referee, self.rng):                      # one draw
            scoring_team.score += 1
            scorer.goals += 1
            if assister is not None:
                assister.assists += 1
            self.emit(m, "GOAL",
                      f"GOAL! {scorer.name} slots it home! "
                      f"({self.home.name} {self.home.score} - {self.away.score} {self.away.name})",
                      scoring_team, scorer, assist=assister.name if assister is not None else None, **extra)
        else:
            self.emit(m, "DISALLOWED_GOAL", f"VAR review: the goal by {scorer.name} is DISALLOWED!",
                      scoring_team, scorer, **extra)

    def attempt_save(self, m, gk, shooter, dfn_team, att_team):
        if not (eligible(gk) and eligible(shooter)):
            return
        impact = shooter.rating / 10.0 + (self.rng.random() * 0.1 - 0.05)     # one draw
        support = (avg_rating(dfn_team, "Defender") or 0.0) / 100.0
        saved = save_chance(gk, support) >= impact
        shooter.shots += 1
        if saved:
            shooter.shots_on_target += 1
            gk.saves += 1
            self.emit(m, "SAVE", f"Brilliant save by {gk.name} denying {shooter.name}!", dfn_team, gk)
        elif self.cfg.wide_when_unsaved:
            self.emit(m, "SHOT", f"{shooter.name} beats the keeper's reach but drags it just wide!",
                      att_team, shooter)
        else:
            # As in the Java: a SAVE event never changes the score.
            shooter.shots_on_target += 1
            self.emit(m, "SHOT", f"{shooter.name} beats the keeper, but the effort is cleared off the line!",
                      att_team, shooter)

    def check_foul(self, m, offender, team):
        if not eligible(offender):
            return
        mood = self.rng.random()                                    # fresh mood per foul
        severity = foul_severity(offender, self.referee, mood)
        if severity <= self.cfg.foul_threshold:
            return
        offender.fouls_committed += 1
        self.emit(m, "FOUL", f"Foul committed by {offender.name}", team, offender)
        self.emit(m, "FREEKICK", f"Free kick awarded against {team.name}", team)
        card = decide_card(severity, self.cfg)
        if card == "RED":
            self.send_off(offender, m)
            self.emit(m, "RED_CARD", f"RED CARD! {offender.name} is sent off!", team, offender)
        elif card == "YELLOW":
            offender.yellow_cards += 1
            self.emit(m, "YELLOW_CARD", f"Yellow card shown to {offender.name}", team, offender)
            if offender.yellow_cards == 2:
                self.send_off(offender, m)
                self.emit(m, "SECOND_YELLOW", f"Second yellow card for {offender.name}!", team, offender)
                self.emit(m, "RED_CARD", f"RED CARD! {offender.name} is dismissed!", team, offender)
        # FIX: the injury check follows the foul only for a player still on the
        # pitch - a sent-off player can no longer be "injured" and replaced.
        if eligible(offender) and injury_happens(offender, severity, self.rng):
            self._injure(m, offender, team)

    def _injure(self, m, player, team):
        leave_pitch(player, m)
        player.injured = True
        self.emit(m, "INJURY", f"{player.name} is injured and cannot continue", team, player)
        sub = injury_replacement(team, player)
        if sub is not None and substitute(team, player, sub, m):
            self.emit(m, "SUBSTITUTION", f"Forced substitution: {sub.name} replaces injured {player.name}",
                      team, sub, player_in=sub.name, player_out=player.name)
        else:
            self.emit(m, "NO_SUBSTITUTE", f"No substitute available for {team.name}; the team plays short!", team)

    def _on_substitute(self, ev):
        m, team, is_home = ev["minute"], ev["team"], ev["is_home"]
        if not sub_allowed(m, team):
            return
        if not at_disadvantage(is_home, self.home_adv, self.away_adv):
            return
        if not wants_sub(self.home_adv, self.away_adv, team.coach_rating, self.rng):
            return
        pair = substitution_pair(team)
        if pair is None:
            return
        out_p, in_p = pair
        if substitute(team, out_p, in_p, m):
            self.emit(m, "SUBSTITUTION", f"Substitution for {team.name}: {in_p.name} comes on for {out_p.name}",
                      team, in_p, player_in=in_p.name, player_out=out_p.name)

    # -- result ------------------------------------------------------------
    def result(self) -> Dict[str, Any]:
        winner = "draw"
        if self.home.score > self.away.score:
            winner = "home"
        elif self.away.score > self.home.score:
            winner = "away"
        total = self.possession[self.home] + self.possession[self.away]
        home_poss = round(self.possession[self.home] / total, 2) if total > 0 else 0.5
        return {
            "seed": self.seed,
            "engine": self.cfg.name,
            "stoppage_minutes": self.stoppage,
            "score": {"home": self.home.score, "away": self.away.score},
            "winner": winner,
            "possession": {"home": home_poss, "away": round(1.0 - home_poss, 2)},
            "events": self.events,
            "teams": {"home": team_summary(self.home), "away": team_summary(self.away)},
            "tactics": {"home": self.tactics[self.home].to_dict(), "away": self.tactics[self.away].to_dict()},
            "styles": {"home": self.styles.get(self.home, "balanced"), "away": self.styles.get(self.away, "balanced")},
            "tactics_impact": {"home": self.impact(self.home), "away": self.impact(self.away)},
        }

    def impact(self, team: Team) -> List[Dict[str, Any]]:
        """Post-match lines about what this side's tactics did (only what the engine changed)."""
        if not self.effects:
            return []
        from backend.tactics import LANE_NAME
        side, eff, out = self.key(team), self.effects[team], []
        mine = [e for e in self.events if e.get("team") == side]
        label: Dict[str, str] = {}                     # v6-C2: a lane can hold a full-back role and a winger role
        for ln in eff.lines:
            if ln.get("lane"):
                label[ln["lane"]] = f"{label[ln['lane']]} + {ln['label']}" if ln["lane"] in label else ln["label"]
        for lane, w in eff.lane_weight.items():
            if w <= 1.0 or lane not in eff.tags:
                continue
            moves = [e for e in mine if e["type"] in ("ASSIST", "ASSIST_FAIL") and e.get("lane") == lane
                     and not str(e.get("tactic", "")).startswith("poor_fit")]
            goals = sum(1 for e in mine if e["type"] == "GOAL" and e.get("lane") == lane and not e.get("counter"))
            extra = round(len(moves) * (1 - 1 / w))
            out.append({"tag": eff.tags[lane], "kind": "benefit",
                        "text": f"{label.get(lane, eff.tags[lane])}: {len(moves)} attacks down the {LANE_NAME[lane]} "
                                f"(about {extra} more than a balanced setup), {goals} goal{'s' if goals != 1 else ''}."})
        against = [e for e in self.events if e["type"] == "COUNTER" and e.get("exposed") == side]
        for lane in ("L", "C", "R"):
            here = [e for e in against if e.get("lane") == lane]
            if here:
                goals = sum(1 for e in self.events if e["type"] == "GOAL" and e.get("counter") and e.get("team") != side
                            and e.get("lane") == lane)
                who = label.get(lane) or (eff.tags.get(lane) or "Your setup").replace("_", " ").capitalize()
                out.append({"tag": eff.tags.get(lane), "kind": "risk",
                            "text": f"{who}: conceded {len(here)} counter-attack{'s' if len(here) != 1 else ''} "
                                    f"down the {LANE_NAME[lane]}, {goals} goal{'s' if goals != 1 else ''}."})
        fails = [e for e in mine if str(e.get("tactic", "")).startswith("poor_fit")]
        if fails:
            out.append({"tag": "poor_fit", "kind": "risk",
                        "text": f"{len(fails)} attacking move{'s' if len(fails) != 1 else ''} broke down because a "
                                f"player did not suit his role ({fails[0].get('player', 'full-back')})."})
        out.extend(self._role_impact(team, eff, mine))
        if abs(eff.chance_mult - 1) >= 0.01:
            moves = sum(1 for e in mine if e["type"] in ("ASSIST", "ASSIST_FAIL"))
            delta = round(moves * (1 - 1 / eff.chance_mult))
            out.append({"tag": "chances", "kind": "benefit" if delta >= 0 else "risk",
                        "text": f"Overall setup: {moves} attacking moves (about {abs(delta)} "
                                f"{'more' if delta >= 0 else 'fewer'} than a balanced setup)."})
        if abs(eff.foul_mult - 1) >= 0.01:
            fouls = sum(1 for e in mine if e["type"] == "FOUL")
            delta = round(fouls * (1 - 1 / eff.foul_mult))
            out.append({"tag": "fouls", "kind": "risk" if delta > 0 else "benefit",
                        "text": f"Pressing and defending style: {fouls} fouls (about {abs(delta)} "
                                f"{'more' if delta >= 0 else 'fewer'} than usual)."})
        return out

    def _role_impact(self, team: Team, eff, mine: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """v6-C2: what the wingers' actions did, and every role interaction by name (A2)."""
        out = []
        words = {"dribble": ("dribble", "beat his man"), "cross": ("cross", "found a team-mate"),
                 "pass": ("pass", "completed")}
        for lane, prof in sorted(eff.actions.items()):
            acts = [e for e in mine if e.get("action") and e.get("lane") == lane]
            if not acts:
                continue
            parts = []
            for action in ("dribble", "cross", "pass"):
                tried = [e for e in acts if e["action"] == action]
                if tried:
                    ok = sum(1 for e in tried if e.get("action_ok"))
                    noun, verb = words[action]
                    parts.append(f"{len(tried)} {noun}{'es' if noun == 'cross' and len(tried) != 1 else 's' if len(tried) != 1 else ''} "
                                 f"({ok} {verb})")
            role = ", ".join(r.replace("_", " ") for r in (prof["style"], prof["width"]) if r != "default")
            failed = sum(1 for e in acts if not e.get("action_ok"))
            out.append({"tag": f"winger_{LANE_NAMES[lane]}", "kind": "risk" if failed > len(acts) / 2 else "benefit",
                        "text": f"{LANE_NAMES[lane].capitalize()} winger {prof['player']} ({role}): "
                                f"{', '.join(parts)}."})
        for inter in eff.interactions:
            lane = inter["lane"]
            label = "Role clash" if inter["kind"] == "collision" else "Role combination"
            detail = ""
            if inter["id"] == "overlap_wide":
                broke = sum(1 for e in mine if e.get("tactic") == inter["tag"])
                crosses = [e for e in mine if e.get("action") == "cross" and e.get("lane") == lane]
                detail = f" {broke} move{'s' if broke != 1 else ''} broke down where they got in each other's way"
                if crosses:
                    detail += (f"; {sum(1 for e in crosses if e.get('action_ok'))} of {len(crosses)} crosses from the "
                               f"{LANE_NAMES[lane]} found a team-mate")
                detail += "."
            elif inter["id"] in ("inverted_false9", "underlap_narrow"):
                centre = [e for e in mine if e["type"] in ("ASSIST", "ASSIST_FAIL") and e.get("lane") == "C"]
                goals = sum(1 for e in mine if e["type"] == "GOAL" and e.get("lane") == "C")
                detail = f" {len(centre)} attacks through the middle, {goals} goal{'s' if goals != 1 else ''}."
            elif inter["id"] == "overlap_narrow":
                moves = [e for e in mine if e["type"] in ("ASSIST", "ASSIST_FAIL") and e.get("lane") == lane]
                detail = f" {len(moves)} attacks down the {LANE_NAMES[lane]}."
            out.append({"tag": inter["tag"], "kind": "risk" if inter["kind"] == "collision" else "benefit",
                        "interaction": inter["id"], "text": f"{label}: {inter['text']}.{detail}"})
        return out


# ---------------------------------------------------------------------------
# Result building / input parsing
# ---------------------------------------------------------------------------
def player_status(p: Player) -> str:
    if p.red_carded:
        return "sent_off"
    if p.injured:
        return "injured"
    if p.substituted_out:
        return "subbed_off"
    if p.on_pitch:
        return "on_pitch"
    return "bench"


def team_summary(team: Team) -> Dict[str, Any]:
    players: List[Player] = []
    seen = set()
    for p in team.starters + team.bench:
        if id(p) not in seen:
            seen.add(id(p))
            players.append(p)
    return {
        "name": team.name,
        "formation": list(team.formation),
        "stats": {
            "shots": sum(p.shots for p in players),
            "shots_on_target": sum(p.shots_on_target for p in players),
            "saves": sum(p.saves for p in players),
            "fouls": sum(p.fouls_committed for p in players),
            "yellow_cards": sum(p.yellow_cards for p in players),
            "red_cards": sum(1 for p in players if p.red_carded),
            "substitutions": team.substitution_count,
        },
        "players": [{
            "name": p.name, "role": p.role, "shirt_number": p.shirt_number,
            "rating": round(p.rating, 2), "is_starter": p.is_starter, "status": player_status(p),
            "yellow_cards": p.yellow_cards, "goals": p.goals, "assists": p.assists,
            "shots": p.shots, "shots_on_target": p.shots_on_target, "saves": p.saves,
            "fouls": p.fouls_committed, "minutes_played": p.minutes_played,
        } for p in players],
    }


def parse_player(d: Dict[str, Any]) -> Player:
    p = Player(name=d["name"], age=d.get("age", 24), nationality=d.get("nationality", "Unknown"),
               role=d["role"], rating=d.get("rating", 7.0), stamina=d.get("stamina", 8.0),
               aggression=d.get("aggression", False), injury_prone=d.get("injury_prone", False),
               conduct=d.get("conduct", True), is_starter=d.get("is_starter", True),
               shirt_number=d.get("shirt_number", 1))
    for key in ("positions", "ath_score", "tech_score", "def_score", "attrs", "slot"):
        if d.get(key) is not None:
            setattr(p, key, d[key])
    if d.get("lane"):
        p.lane = d["lane"]
    return p


def _view(p: Player) -> Dict[str, Any]:
    """The dict shape formation.assign / tactics.compute_effects expect, pointing back at the player."""
    return {"name": p.name, "role": p.role, "rating": p.rating, "positions": p.positions,
            "ath_score": p.ath_score, "tech_score": p.tech_score, "def_score": p.def_score,
            "attrs": p.attrs, "obj": p}


def parse_team(d: Dict[str, Any]) -> Team:
    formation = d.get("formation", (4, 4, 2))
    if isinstance(formation, str):
        formation = tuple(int(x) for x in formation.split("-"))
    return Team(name=d["name"], formation=formation,
                starters=[parse_player(p) for p in d.get("starters", [])],
                bench=[parse_player(p) for p in d.get("bench", [])],
                league_strength=d.get("league_strength", 7.0), coach_rating=d.get("coach_rating", 7.0))


def parse_referee(r) -> Referee:
    if isinstance(r, Referee):
        return copy.deepcopy(r)
    if isinstance(r, str):
        rating, patience = REFEREE_PRESETS.get(r.lower(), (6.0, True))
        return Referee(rating, patience)
    return Referee(r.get("rating", 6.0), r.get("patience", True))


def resolve_profile(config):
    if isinstance(config, str):
        if config not in PROFILES:
            raise ValueError(f"Unknown engine profile: {config}")
        return PROFILES[config]
    return config or CALIBRATED


def build_match(home, away, referee, seed: Optional[int] = None, config=None,
                home_tactics=None, away_tactics=None, fit_thresholds=None) -> "Match":
    """A Match ready to step. Inputs are copied, so they are never modified."""
    from backend.tactics import Tactics
    as_tactics = lambda t: t if (t is None or isinstance(t, Tactics)) else Tactics.from_dict(t)
    h = parse_team(copy.deepcopy(home)) if isinstance(home, dict) else copy.deepcopy(home)
    a = parse_team(copy.deepcopy(away)) if isinstance(away, dict) else copy.deepcopy(away)
    return Match(h, a, parse_referee(referee), seed, resolve_profile(config),
                 as_tactics(home_tactics), as_tactics(away_tactics), fit_thresholds)


def replay(match: "Match", decisions: List[Dict[str, Any]], until: int = None) -> "Match":
    """Play `match` up to `until` (default: full time), applying each decision at its minute.
    Used by live coaching: the server keeps only the seed and the decision list."""
    for d in sorted(decisions, key=lambda d: d["minute"]):
        if until is not None and d["minute"] >= until:
            break
        match.run_until(d["minute"])
        match.apply_decision(d["minute"], d["side"], d["change"])
    match.run_until(Match.MINUTES if until is None else until)
    return match


def prepare_teams(home, away):
    """Parse team dicts once (for many fast simulations of the same pairing)."""
    h = parse_team(copy.deepcopy(home)) if isinstance(home, dict) else copy.deepcopy(home)
    a = parse_team(copy.deepcopy(away)) if isinstance(away, dict) else copy.deepcopy(away)
    return h, a


def _clone_team(team: "Team") -> "Team":
    """Copy a prepared team for one simulation: new Team and Player objects (their match state is
    per simulation), sharing only read-only data (attribute dicts, position strings). Much cheaper than
    copy.deepcopy, which dominated the fast path."""
    t = copy.copy(team)
    players = {id(p): copy.copy(p) for p in team.starters + team.bench}
    t.starters = [players[id(p)] for p in team.starters]
    t.bench = [players[id(p)] for p in team.bench]
    return t


def simulate_score(home: "Team", away: "Team", referee, seed: int, config=None, home_tactics=None,
                   away_tactics=None, fit_thresholds=None) -> Tuple[int, int]:
    """Fast path (chunk 5B projections): play a whole match without commentary and return (home, away)
    goals. Same seed and inputs -> exactly the score simulate_match gives (commentary never touches the RNG).
    `home`/`away` are prepared Team objects; they are copied, never modified."""
    from backend.tactics import Tactics
    as_tactics = lambda t: t if (t is None or isinstance(t, Tactics)) else Tactics.from_dict(t)
    m = Match(_clone_team(home), _clone_team(away), parse_referee(referee), seed, resolve_profile(config),
              as_tactics(home_tactics), as_tactics(away_tactics), fit_thresholds, quiet=True)
    m._ran = True
    m.run_until(Match.MINUTES)
    return m.home.score, m.away.score


def simulate_match(home, away, referee, seed: Optional[int] = None, config=None,
                   home_tactics=None, away_tactics=None, decisions=None, fit_thresholds=None) -> Dict[str, Any]:
    """Run one full match. `config` is an EngineConfig or a profile name ("calibrated" default,
    or "java"); tactics are Tactics objects or dicts; decisions as for replay()."""
    m = build_match(home, away, referee, seed, config, home_tactics, away_tactics, fit_thresholds)
    m._ran = True
    replay(m, decisions or [])
    return m.result()
