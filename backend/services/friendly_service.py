"""
Friendlies against a bot (v6-C7d, chunk 7c Part 5 as replaced): the only match outside the league.

  * The opponent is always a bot: a real club from any division (the manager picks one) or, from the Simulate
    button, a club of the manager's own division picked at random. No route takes another manager as an
    opponent; there is no user-versus-user play of any kind.
  * The manager's team plays at home with the saved XI and tactics (the team must be made: a complete squad and a
    saved lineup). Both sides play on the same footing as in a league match.
  * A fresh random seed for every match, stored with it, so the report replays exactly.
  * The result is stored in `friendlies` and shown in the match history tagged "Friendly" (Messages > Matches and
    My Team). It changes nothing else: no league table, title, division, rating or growth.
  * At most FRIENDLY_PER_DAY (GUESS 5) per manager per day (UTC).
"""
from __future__ import annotations

import json
import random
import sqlite3
from typing import Any, Dict, List

from backend import config
from backend import divisions as D
from backend.engine import simulate_match
from backend.services.errors import Conflict, NotFound, TooManyRequests
from backend.services.squad_service import SQUAD_SIZE, TEAM_NOT_MADE, squad_rows, squad_strength, team_made


def limit_message() -> str:
    return (f"You have played {config.FRIENDLY_PER_DAY} friendlies today, the most allowed in a day. "
            "Play again tomorrow.")


class FriendlyService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def played_today(self, user_id: int) -> int:
        """Friendlies since midnight UTC (SQLite stores CURRENT_TIMESTAMP in UTC)."""
        return self.conn.execute("SELECT COUNT(*) FROM friendlies WHERE user_id = ? AND created_at >= date('now')",
                                 (user_id,)).fetchone()[0]

    def allowance(self, user_id: int) -> Dict[str, int]:
        played = self.played_today(user_id)
        return {"limit": config.FRIENDLY_PER_DAY, "played_today": played,
                "left_today": max(0, config.FRIENDLY_PER_DAY - played)}

    def opponents(self, user_id: int) -> Dict[str, Any]:
        """Every bot a friendly can be played against, by division. Bots only: real clubs, never a manager."""
        players = squad_rows(self.conn, user_id)
        rating = squad_strength(players) if len(players) == SQUAD_SIZE else None
        return {"your_division": D.division_of(rating) if rating is not None else None, "team_rating": rating,
                "team_made": team_made(self.conn, user_id), **self.allowance(user_id),
                "divisions": [{**d, "opponents": [{"id": c["id"], "name": c["name"], "rating": c["rating"], "is_bot": True}
                                                  for c in D.clubs_in(self.conn, d["division"])]}
                              for d in D.overview(self.conn)]}

    def random_opponent(self, user_id: int) -> int:
        """A club of the manager's own division, picked at random (the Simulate button)."""
        rating = squad_strength(squad_rows(self.conn, user_id))
        pick = D.bots_for(self.conn, D.division_of(rating), 1, seed=random.SystemRandom().randint(1, 10_000_000))
        return pick[0]["id"]

    def play(self, user_id: int, bot_team_id: int, source: str = "chosen") -> Dict[str, Any]:
        if not team_made(self.conn, user_id):
            raise Conflict(TEAM_NOT_MADE)
        club = self.conn.execute("SELECT id, name FROM teams WHERE id = ?", (bot_team_id,)).fetchone()
        if club is None or club["id"] not in D.club_ratings(self.conn):
            raise NotFound("That club is not a bot you can play")
        if self.played_today(user_id) >= config.FRIENDLY_PER_DAY:
            raise TooManyRequests(limit_message())
        from backend.db.database import fit_thresholds
        from backend.services.league_service import LeagueService
        league = LeagueService(self.conn)
        user = self.conn.execute("SELECT club_name FROM users WHERE id = ?", (user_id,)).fetchone()
        me = {"id": None, "user_id": user_id, "bot_team_id": None, "display_name": user["club_name"]}
        bot = {"id": None, "user_id": None, "bot_team_id": club["id"], "display_name": club["name"]}
        seed = random.SystemRandom().randint(1, 10_000_000)            # fresh for every match, stored with it
        home, home_tactics = league.engine_side(me, 0)                    # the saved XI and tactics
        away, away_tactics = league.engine_side(bot, 0)
        ref = random.Random(seed).choice(self.conn.execute("SELECT * FROM referees ORDER BY id").fetchall())
        referee = {"id": ref["id"], "name": ref["name"], "rating": ref["rating"], "patience": bool(ref["patience"])}
        result = simulate_match(home, away, referee, seed, home_tactics=home_tactics.to_dict(),
                                away_tactics=away_tactics.to_dict(), fit_thresholds=fit_thresholds(self.conn))
        division = D.division_of(D.club_ratings(self.conn)[club["id"]])
        result["seed"] = seed
        result["meta"] = {"referee": referee, "friendly": {"opponent": club["name"], "bot_team_id": club["id"],
                                                           "division": division, "source": source}}
        h, a = result["score"]["home"], result["score"]["away"]
        # the daily limit is checked again inside one write transaction, so two quick presses cannot pass it together
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            if self.played_today(user_id) >= config.FRIENDLY_PER_DAY:
                raise TooManyRequests(limit_message())
            cur = self.conn.execute(
                "INSERT INTO friendlies(user_id, bot_team_id, seed, division, home_score, away_score, result_json, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, club["id"], seed, division, h, a, json.dumps(result), source))
            friendly_id = cur.lastrowid
            verdict = "won" if h > a else "lost" if h < a else "drew"
            self.conn.execute("INSERT INTO notifications(user_id, kind, text, link) VALUES (?, 'friendly', ?, ?)",
                              (user_id, f"Friendly: you {verdict} {h}-{a} against {club['name']} ({D.name(division)}).",
                               f"match.html?friendly={friendly_id}"))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        result["friendly_id"] = friendly_id
        return result

    def get(self, user_id: int, friendly_id: int) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM friendlies WHERE id = ? AND user_id = ?", (friendly_id, user_id)).fetchone()
        if row is None:
            raise NotFound("Friendly not found")
        result = json.loads(row["result_json"])
        result.update({"friendly_id": row["id"], "seed": row["seed"], "played_at": row["created_at"]})
        return result

    def history(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT f.id, f.created_at, f.division, f.home_score, f.away_score, f.seed, f.source, t.name AS opponent "
            "FROM friendlies f JOIN teams t ON t.id = f.bot_team_id WHERE f.user_id = ? ORDER BY f.id DESC LIMIT ?",
            (user_id, max(1, min(int(limit), 50)))).fetchall()
        return [{**dict(r), "tag": "Friendly", "link": f"match.html?friendly={r['id']}",
                 "outcome": "W" if r["home_score"] > r["away_score"] else "L" if r["home_score"] < r["away_score"] else "D"}
                for r in rows]
