"""Builds engine teams from the database, runs the engine and stores the result."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Optional

from backend import config
from backend.engine import simulate_match
from backend.services.errors import NotFound
from backend.services.lineup import build_lineup, parse_formation


def _row_to_player(r: sqlite3.Row) -> Dict[str, Any]:
    keys = r.keys()
    return {
        "name": r["name"], "age": r["age"], "nationality": r["nationality"], "role": r["role"],
        "rating": r["rating"], "stamina": r["stamina"], "aggression": bool(r["aggression"]),
        "injury_prone": bool(r["injury_prone"]), "conduct": bool(r["conduct"]),
        "shirt_number": r["shirt_number"],
        # tactics (Sprint 5)
        "positions": r["positions"] if "positions" in keys else None,
        "ath_score": r["ath_score"] if "ath_score" in keys else None,
        "tech_score": r["tech_score"] if "tech_score" in keys else None,
        "def_score": r["def_score"] if "def_score" in keys else None,
        "attrs": json.loads(r["attrs"]) if "attrs" in keys and r["attrs"] else None,
    }


class MatchService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # -- lookups -----------------------------------------------------------
    def list_teams(self, query: str = "", league: str = ""):
        sql = ("SELECT t.id, t.name, l.name AS league, t.avg_overall FROM teams t "
               "JOIN leagues l ON l.id = t.league_id WHERE 1=1")
        args = []
        if query:
            sql += " AND t.name LIKE ?"
            args.append(f"%{query}%")
        if league:
            sql += " AND l.name = ?"
            args.append(league)
        sql += " ORDER BY t.name"
        return [dict(r) for r in self.conn.execute(sql, args)]

    def list_leagues(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT l.name, ROUND(l.strength, 2) AS strength, COUNT(t.id) AS teams FROM leagues l "
            "JOIN teams t ON t.league_id = l.id GROUP BY l.id ORDER BY l.strength DESC")]

    def list_referees(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT id, name, rating, patience FROM referees ORDER BY id")]

    def team_row(self, team_id: int) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT t.id, t.name, t.avg_overall, l.name AS league, l.strength AS league_strength, "
            "c.name AS coach_name, c.rating AS coach_rating FROM teams t "
            "JOIN leagues l ON l.id = t.league_id JOIN coaches c ON c.team_id = t.id WHERE t.id = ?",
            (team_id,)).fetchone()
        if row is None:
            raise NotFound(f"Team {team_id} not found")
        return row

    # -- team building -----------------------------------------------------
    def build_team(self, team_id: int, formation_text: str) -> Dict[str, Any]:
        formation = parse_formation(formation_text)
        t = self.team_row(team_id)
        squad = [_row_to_player(r) for r in self.conn.execute(
            "SELECT * FROM players WHERE team_id = ?", (team_id,))]
        lineup = build_lineup(squad, formation, config.BENCH_SIZE)
        return {
            "id": t["id"], "name": t["name"], "league": t["league"], "formation": formation,
            "league_strength": t["league_strength"], "coach_rating": t["coach_rating"],
            "coach_name": t["coach_name"], "avg_overall": t["avg_overall"],
            "starters": lineup["starters"], "bench": lineup["bench"], "notes": lineup["notes"],
        }

    # -- simulation --------------------------------------------------------
    def simulate(self, home_id: int, away_id: int, home_formation: str, away_formation: str,
                 referee_id: Optional[int], seed: Optional[int], engine: str = "calibrated") -> Dict[str, Any]:
        if home_id == away_id:
            raise ValueError("Home and away teams must be different")
        home = self.build_team(home_id, home_formation)
        away = self.build_team(away_id, away_formation)
        referee = None
        if referee_id is not None:
            referee = self.conn.execute("SELECT * FROM referees WHERE id = ?", (referee_id,)).fetchone()
            if referee is None:
                raise NotFound(f"Referee {referee_id} not found")
        referee_dict = ({"rating": referee["rating"], "patience": bool(referee["patience"])}
                        if referee else {"rating": 6.0, "patience": True})

        result = simulate_match(home, away, referee_dict, seed, config=engine)
        result["meta"] = {
            "home": {"id": home["id"], "league": home["league"], "coach": home["coach_name"],
                     "avg_overall": home["avg_overall"], "notes": home["notes"]},
            "away": {"id": away["id"], "league": away["league"], "coach": away["coach_name"],
                     "avg_overall": away["avg_overall"], "notes": away["notes"]},
            "referee": ({"id": referee["id"], "name": referee["name"], "rating": referee["rating"],
                         "patience": bool(referee["patience"])} if referee else None),
        }
        cur = self.conn.execute(
            "INSERT INTO matches(home_team_id, away_team_id, home_formation, away_formation, referee_id, seed,"
            " home_score, away_score, winner, result_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (home_id, away_id, home_formation, away_formation, referee_id, result["seed"],
             result["score"]["home"], result["score"]["away"], result["winner"], json.dumps(result)))
        self.conn.commit()
        result["match_id"] = cur.lastrowid
        return result

    def recent_matches(self, limit: int = 10):
        return [dict(r) for r in self.conn.execute(
            "SELECT m.id, m.seed, m.home_score, m.away_score, m.winner, m.created_at, "
            "h.name AS home, a.name AS away FROM matches m "
            "JOIN teams h ON h.id = m.home_team_id JOIN teams a ON a.id = m.away_team_id "
            "ORDER BY m.id DESC LIMIT ?", (limit,))]

    def get_match(self, match_id: int) -> Dict[str, Any]:
        row = self.conn.execute("SELECT result_json FROM matches WHERE id = ?", (match_id,)).fetchone()
        if row is None:
            raise NotFound(f"Match {match_id} not found")
        result = json.loads(row["result_json"])
        result["match_id"] = match_id
        return result
