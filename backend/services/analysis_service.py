"""
Season analysis (v6-C7): one league season of the manager's club, match by match.

Everything comes from data the app already keeps: the played fixtures (results, formations in the stored report),
the standings engine (the table after each matchday is the same ranking as the league table, run on the matches
played up to that matchday) and the decision log (`tactical_decisions`: the tactics at kickoff and the live calls).
The only new arithmetic is running totals.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional

from backend.services.errors import NotFound
from backend.standings_engine import rank
from backend.tactics import ROLE_WORD, Tactics

SHORT = {"fullback_left": "LB", "fullback_right": "RB", "cb_style": "CBs", "cb_distribution": "CBs",
         "dm_marking": "6/8", "dm_passing": "6/8", "cam_role": "10", "winger_left": "LW", "winger_right": "RW",
         "winger_left_width": "LW", "winger_right_width": "RW"}


def tactics_items(tactics: Optional[Dict[str, Any]]) -> List[str]:
    """Short labels of the settings that differ from the balanced default, e.g. ['high line', 'LB overlapping']."""
    if not tactics:
        return []
    default = Tactics().to_dict()
    out = []
    for field, value in tactics.items():
        if field not in default or value == default[field]:
            continue
        if field == "defensive_line":
            out.append(f"{value} line")
        elif field == "pressing":
            out.append(f"{value} press")
        elif field == "striker":
            out.append(ROLE_WORD.get(value, value))
        else:
            out.append(f"{SHORT.get(field, field)} {ROLE_WORD.get(value, value)}")
    return out


class AnalysisService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def seasons(self, user_id: int) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT l.id, l.name, l.tier, l.status, m.id AS member_id FROM league_members m "
            "JOIN fantasy_leagues l ON l.id = m.league_id WHERE m.user_id = ? AND l.kind = 'league' ORDER BY m.id DESC",
            (user_id,)).fetchall()
        return [dict(r) for r in rows]

    def season(self, user_id: int, league_id: Optional[int] = None) -> Dict[str, Any]:
        from backend.services.league_service import LEAGUE_SIZE, LeagueService
        seasons = self.seasons(user_id)
        chosen = seasons[0] if league_id is None and seasons else next((s for s in seasons if s["id"] == league_id), None)
        if league_id is not None and chosen is None:
            raise NotFound("That season is not one of yours")
        if chosen is None:
            return {"seasons": [], "season": None, "matches": [], "standing": None}
        svc = LeagueService(self.conn)
        lid, me = chosen["id"], chosen["member_id"]
        teams = [{"id": m["id"], "member_id": m["id"], "name": m["display_name"], "user_id": m["user_id"]}
                 for m in svc.members(lid)]
        names = {t["id"]: t["name"] for t in teams}
        rules = svc.rules_for(lid)
        played = self.conn.execute("SELECT * FROM fixtures WHERE league_id = ? AND status = 'played' "
                                   "ORDER BY matchday, id", (lid,)).fetchall()
        log = self._decision_log(user_id, [f["id"] for f in played])
        matches, gf_total, ga_total = [], 0, 0
        for f in played:
            if me not in (f["home_member_id"], f["away_member_id"]):
                continue
            venue = "home" if f["home_member_id"] == me else "away"
            gf, ga = (f["home_score"], f["away_score"]) if venue == "home" else (f["away_score"], f["home_score"])
            gf_total, ga_total = gf_total + gf, ga_total + ga
            upto = [(x["home_member_id"], x["away_member_id"], x["home_score"], x["away_score"])
                    for x in played if x["matchday"] <= f["matchday"]]
            row = next(r for r in rank(teams, upto, rules) if r["member_id"] == me)
            report = json.loads(f["result_json"]) if f["result_json"] else {}
            formation = (report.get("teams", {}).get(venue, {}) or {}).get("formation")
            entry = log.get(f["id"], {})
            calls = {d.get("minute"): d.get("call") for d in report.get("decisions", []) if isinstance(d, dict)}
            for call in entry.get("live", []):
                call["call"] = calls.get(call["minute"])
            matches.append({
                "fixture_id": f["id"], "matchday": f["matchday"], "venue": venue,
                "opponent": names[f["away_member_id"] if venue == "home" else f["home_member_id"]],
                "goals_for": gf, "goals_against": ga, "outcome": "W" if gf > ga else "L" if gf < ga else "D",
                "goals_for_total": gf_total, "goals_against_total": ga_total,
                "points_after": row["pts"], "position_after": row["position"], "played_after": row["p"],
                "formation": "-".join(str(n) for n in formation) if formation else None,
                "tactics": tactics_items(entry.get("pre")), "live": entry.get("live", []),
                "report": f"match.html?fixture={f['id']}"})
        table = svc.standings(lid)
        mine = next((r for r in table if r["member_id"] == me), None)
        last = self.conn.execute("SELECT MAX(matchday) FROM fixtures WHERE league_id = ?", (lid,)).fetchone()[0]
        return {"seasons": [{k: s[k] for k in ("id", "name", "tier", "status")} for s in seasons],
                "season": {"id": lid, "name": chosen["name"], "tier": chosen["tier"], "status": chosen["status"],
                           "clubs": len(teams), "matchdays": last or 2 * (LEAGUE_SIZE - 1)},
                "matches": matches,
                "standing": {k: mine[k] for k in ("position", "p", "w", "d", "l", "gf", "ga", "gd", "pts")} if mine else None}

    def _decision_log(self, user_id: int, fixture_ids: List[int]) -> Dict[int, Dict[str, Any]]:
        """fixture id -> {'pre': tactics at kickoff, 'live': [{minute, label, call}]} from the decision log."""
        if not fixture_ids:
            return {}
        marks = ",".join("?" * len(fixture_ids))
        rows = self.conn.execute(
            f"SELECT fixture_id, phase, minute, tactics_after, options_offered, option_chosen, followed_assistant "
            f"FROM tactical_decisions WHERE user_id = ? AND fixture_id IN ({marks}) ORDER BY fixture_id, minute, id",
            (user_id, *fixture_ids)).fetchall()
        out: Dict[int, Dict[str, Any]] = {}
        for r in rows:
            entry = out.setdefault(r["fixture_id"], {"pre": None, "live": []})
            if r["phase"] == "pre":
                entry["pre"] = json.loads(r["tactics_after"]) if r["tactics_after"] else None
                continue
            offered = json.loads(r["options_offered"]) if r["options_offered"] else []
            label = next((o["label"] for o in offered if o.get("id") == r["option_chosen"]), r["option_chosen"])
            entry["live"].append({"minute": r["minute"], "label": label,
                                  "followed_assistant": bool(r["followed_assistant"])})
        return out
