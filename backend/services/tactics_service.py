"""Tactics for managers and bots: lineup slots, preview, scout report (Sprint 5, slice 1)."""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional

from backend import formation as F
from backend.db.database import fit_thresholds
from backend.services.errors import Conflict, Forbidden, NotFound
from backend.tactics import (LANE_NAME, STYLE_LABEL, Tactics, available_roles, bot_style, compute_effects,
                             opponent_style, slot_jobs, style_tactics)

def bot_formation(team_id: int, matchday: int = 0) -> str:
    """A computer-run club always plays the formation of its style (see tactics.STYLE_FORMATION)."""
    from backend.tactics import STYLE_FORMATION
    return STYLE_FORMATION[bot_style(team_id)]


def mean_pace(players: List[Dict]) -> Optional[float]:
    vals = [p.get("ath_score") for p in players if p.get("role") == "Attacker" and p.get("ath_score") is not None]
    return sum(vals) / len(vals) if vals else None


SLOT_NAME = {"GK": "Goalkeeper", "LB": "Left back", "RB": "Right back", "LWB": "Left wing-back",
             "RWB": "Right wing-back", "LCB": "Left centre-back", "CB": "Centre-back", "RCB": "Right centre-back",
             "LM": "Left midfielder", "RM": "Right midfielder", "LCM": "Left central midfielder",
             "CM": "Central midfielder", "RCM": "Right central midfielder", "LW": "Left winger", "RW": "Right winger",
             "ST": "Striker", "LST": "Left striker", "RST": "Right striker"}


def slot_view(assigned: List[Dict], tactics: Tactics, thresholds: Dict, formation=None) -> List[Dict]:
    """Slots for the pitch view: where each player stands, his tactical role (v6-C2) and how well he fits it."""
    from backend import formation as F
    if formation is None:                          # older callers: infer the shape from the slots
        counts = {r: sum(1 for a in assigned if a["role"] == r) for r in ("Defender", "Midfielder", "Attacker")}
        formation = f"{counts['Defender']}-{counts['Midfielder']}-{counts['Attacker']}"
    jobs = slot_jobs(tactics, formation, assigned, thresholds)
    order = [s["slot"] for s in F.slots(formation)]
    out = []
    for a in assigned:
        p = a["player"]
        job = jobs.get(a["slot"], {})
        out.append({"slot": a["slot"], "x": a["x"], "y": a["y"], "lane": a["lane"], "role": a["role"],
                    "index": order.index(a["slot"]) if a["slot"] in order else None,
                    "slot_name": SLOT_NAME.get(a["slot"], a["slot"]),
                    "player_id": p.get("id"), "name": p.get("name"), "overall": p.get("overall"),
                    "natural": a["natural"], "fit": job.get("fit"), "job": job.get("job"),
                    "job_label": job.get("label"), "reason": job.get("reason", "")})
    return out


def zones(assigned: List[Dict], effects=None) -> Dict[str, Dict[str, float]]:
    """Lane attack/defence ratings, adjusted by the tactics' effects when given."""
    base = F.lane_ratings(assigned)
    if effects is None:
        return base
    out = {}
    for lane, r in base.items():
        att = r["attack"] * (1 + 0.5 * (effects.lane_weight[lane] - 1)) * effects.chance_mult ** 0.5
        dfn = r["defence"] * effects.resistance_mult * (1 - 0.5 * effects.exposure[lane])
        out[lane] = {"attack": round(att, 2), "defence": round(dfn, 2)}
    return out


class TacticsService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.thresholds = fit_thresholds(conn)

    # ------------------------------------------------------------- opponents
    def opponent_of_next_fixture(self, user_id: int) -> Optional[Dict[str, Any]]:
        from backend.services.league_service import LeagueService
        view = LeagueService(self.conn).view(user_id)
        nf = view.get("next_fixture") if view.get("league") else None
        if not nf:
            return None
        opp_id = nf["away_member_id"] if nf["venue"] == "home" else nf["home_member_id"]
        return self.side_profile(opp_id, nf["matchday"])

    def side_profile(self, member_id: int, matchday: int) -> Dict[str, Any]:
        """Formation, tactics, players, slots and style of a league member (bot or manager)."""
        from backend.services import squad_service
        from backend.services.match_service import MatchService
        m = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (member_id,)).fetchone()
        if m is None:
            raise NotFound("League member not found")
        if m["user_id"]:
            lu = squad_service.get_lineup(self.conn, m["user_id"])
            by_id = {p["id"]: p for p in lu["players"]}
            starters = [by_id[i] for i in lu["starter_ids"] if i in by_id]
            formation = lu["formation"]
            tactics = Tactics.from_dict(lu["tactics"]).for_formation(formation)
            style = opponent_style(tactics, mean_pace(starters))
            if lu.get("slot_order") and len(starters) == 11:      # Part B: the coach's own placement
                assigned = F.assign_in_order(formation, starters)
                return {"member_id": member_id, "name": m["display_name"], "is_bot": False, "formation": formation,
                        "tactics": tactics, "style": style, "assigned": assigned, "starters": starters}
        else:
            formation = bot_formation(m["bot_team_id"], matchday)
            team = MatchService(self.conn).build_team(m["bot_team_id"], formation)
            starters = team["starters"]
            style = bot_style(m["bot_team_id"])
            tactics = style_tactics(style, formation)
        assigned = F.assign(formation, starters)
        return {"member_id": member_id, "name": m["display_name"], "is_bot": m["user_id"] is None,
                "formation": formation, "tactics": tactics, "style": style, "assigned": assigned, "starters": starters}

    # ------------------------------------------------------------- preview
    def preview(self, user_id: int, formation: str, tactics_dict: Dict, starter_ids: Optional[List[int]] = None,
                slot_order: bool = False) -> Dict:
        """`slot_order=True` (Part B): starter_ids are in slot order and each player is shown in his chosen spot."""
        from backend.services import squad_service
        players = squad_service.squad_rows(self.conn, user_id)
        if len(players) != squad_service.SQUAD_SIZE:
            raise Conflict("Complete your 16-player squad first")
        ids = starter_ids or squad_service.auto_lineup(players, formation)
        squad_service.validate_lineup(players, formation, ids)
        by_id = {p["id"]: p for p in players}
        tactics = Tactics.from_dict(tactics_dict).for_formation(formation)
        if slot_order and starter_ids:
            assigned = F.assign_in_order(formation, [by_id[int(i)] for i in ids])
        else:
            assigned = F.assign(formation, [by_id[int(i)] for i in ids])
        opp = self.opponent_of_next_fixture(user_id)
        opp_style = opp["style"] if opp else "balanced"
        eff = compute_effects(tactics, formation, assigned, self.thresholds, opp_style,
                              opp["tactics"].defensive_line if opp else "medium")
        mine = zones(assigned, eff)
        theirs = None
        if opp:
            their_eff = compute_effects(opp["tactics"], opp["formation"], opp["assigned"], self.thresholds,
                                        opponent_style(tactics, mean_pace([a["player"] for a in assigned])),
                                        tactics.defensive_line)
            theirs = zones(opp["assigned"], their_eff)
        advantage = None
        if theirs:
            # my attack in a lane meets their defence in the mirrored lane (my left = their right)
            mirror = {"L": "R", "C": "C", "R": "L"}
            advantage = {ln: round(mine[ln]["attack"] - theirs[mirror[ln]]["defence"]
                                   - (theirs[mirror[ln]]["attack"] - mine[ln]["defence"]), 2) for ln in mine}
        return {"formation": formation, "tactics": tactics.to_dict(), "back_four": formation.startswith("4"),
                "available": available_roles(formation),
                "slots": slot_view(assigned, tactics, self.thresholds, formation), "lines": eff.lines,
                "interactions": eff.interactions, "warnings": eff.warnings,
                "summary": {"chance_mult": round(eff.chance_mult, 3), "resistance_mult": round(eff.resistance_mult, 3),
                            "foul_mult": round(eff.foul_mult, 3), "possession": round(eff.possession, 3),
                            "lane_weight": {k: round(v, 2) for k, v in eff.lane_weight.items()},
                            "exposure": {k: round(v, 2) for k, v in eff.exposure.items()}},
                "zones": mine, "opponent_zones": theirs, "advantage": advantage,
                "opponent": {"name": opp["name"], "style": opp_style, "style_label": STYLE_LABEL[opp_style],
                             "formation": opp["formation"]} if opp else None}

    # ------------------------------------------------------------- scout report
    def scout(self, fixture_id: int, user_id: int) -> Dict:
        f = self.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        if f is None:
            raise NotFound("Fixture not found")
        me = self.conn.execute("SELECT * FROM league_members WHERE user_id = ? AND league_id = ?",
                               (user_id, f["league_id"])).fetchone()
        if me is None or me["id"] not in (f["home_member_id"], f["away_member_id"]):
            raise Forbidden("You can only scout your own matches")
        opp_id = f["away_member_id"] if f["home_member_id"] == me["id"] else f["home_member_id"]
        opp = self.side_profile(opp_id, f["matchday"])
        z = zones(opp["assigned"], compute_effects(opp["tactics"], opp["formation"], opp["assigned"], self.thresholds))
        strongest = max(z, key=lambda ln: z[ln]["attack"])
        weakest = min(z, key=lambda ln: z[ln]["defence"])
        runners = sorted((a for a in opp["assigned"] if a["role"] in ("Attacker", "Midfielder")),
                         key=lambda a: -(a["player"].get("ath_score") or 0))
        fastest = runners[0]["player"] if runners else None
        side = lambda ln: {"L": "left", "C": "centre", "R": "right"}[ln]
        notes = [f"They attack most dangerously down their {side(strongest)}.",
                 f"Their weakest defensive lane is their {side(weakest)} (your {side({'L': 'R', 'C': 'C', 'R': 'L'}[weakest])})."]
        if fastest and (fastest.get("ath_score") or 0) >= 75:
            notes.append(f"Pace threat: {fastest['name']} (athletic {fastest['ath_score']}) - a high line is a gamble.")
        tips = {"park_the_bus": "They sit deep: overlapping full-backs and a high line can pin them in.",
                "high_press": "They press high: inverted full-backs can get trapped; a direct, safer build-up helps.",
                "possession": "They keep the ball: high pressing can unsettle them.",
                "wing_play": "They attack the flanks: a deep line keeps bodies in the box for crosses.",
                "counter_attack": "They break fast: overlapping full-backs and a high line leave space behind.",
                "balanced": "No strong pattern: play to your own players' strengths."}
        return {"fixture_id": fixture_id, "opponent": opp["name"], "is_bot": opp["is_bot"],
                "formation": opp["formation"], "style": opp["style"], "style_label": STYLE_LABEL[opp["style"]],
                "tactics": opp["tactics"].to_dict(), "zones": z, "notes": notes, "tip": tips[opp["style"]]}
