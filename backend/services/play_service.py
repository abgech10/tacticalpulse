"""
My Team does the match play (v6-C7d, chunk 7d): where a signed-in manager lands, and the Simulate button.

Where a signed-in manager lands (the home page, `/` and `index.html`, routes by state):
  1. no team yet (the squad is not complete, or no lineup is saved)  -> My Team, to build it;
  2. the team is made and a league match is due                      -> straight to that match (the live page);
  3. the team is made and no match is due                            -> My Team.
A visitor who is not signed in still gets the start page.

Simulate plays one match with the saved XI and tactics against a bot:
  1. the due league fixture, if there is one (the existing live-match flow, with its pauses and report);
  2. otherwise a friendly against a club of the manager's own division (friendly_service).
It is available only once the team is made. Every press uses a fresh random seed, stored with the match. The manager
does not choose the opponent, formation, referee, engine or seed: the server takes no settings at all.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Optional

from backend import divisions as D
from backend.services.errors import Conflict
from backend.services.squad_service import SQUAD_SIZE, TEAM_NOT_MADE, squad_rows, squad_strength, team_made

SIMULATE_TAKES_NOTHING = ("Simulate plays your own team against a bot, with your saved lineup and tactics: it takes no "
                          "clubs, formation, referee, engine or seed.")


def due_fixture(conn: sqlite3.Connection, user_id: int) -> Optional[Dict[str, Any]]:
    """The manager's next league match that can be played now: the earliest scheduled fixture of his running league
    (None when the other manager of that match is coaching it live)."""
    row = conn.execute(
        "SELECT f.id, f.matchday, f.home_member_id, f.away_member_id, m.id AS member_id, l.id AS league_id, "
        "l.name AS league_name FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
        "JOIN fixtures f ON f.league_id = l.id WHERE m.user_id = ? AND l.kind = 'league' AND l.status = 'active' "
        "AND f.status = 'scheduled' AND (f.home_member_id = m.id OR f.away_member_id = m.id) "
        "ORDER BY f.matchday, f.id LIMIT 1", (user_id,)).fetchone()
    if row is None:
        return None
    live = conn.execute("SELECT user_id, status FROM live_matches WHERE fixture_id = ?", (row["id"],)).fetchone()
    running = live is not None and live["status"] == "running"
    if running and live["user_id"] != user_id:
        return None
    home = row["home_member_id"] == row["member_id"]
    opp = conn.execute("SELECT display_name, user_id FROM league_members WHERE id = ?",
                       (row["away_member_id"] if home else row["home_member_id"],)).fetchone()
    return {"fixture_id": row["id"], "matchday": row["matchday"], "league_id": row["league_id"],
            "league_name": row["league_name"], "venue": "home" if home else "away", "opponent": opp["display_name"],
            "opponent_is_bot": opp["user_id"] is None, "live": running}


def home_target(conn: sqlite3.Connection, user_id: int) -> str:
    """Where `/` sends a signed-in manager."""
    if not team_made(conn, user_id):
        return "/squad.html"
    f = due_fixture(conn, user_id)
    return f"/live.html?fixture={f['fixture_id']}" if f else "/squad.html"


def status(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    """What Simulate would do now, or why it is disabled; and the team's division (My Team)."""
    from backend.services.friendly_service import FriendlyService, limit_message
    from backend.services.league_service import LeagueService
    made = team_made(conn, user_id)
    players = squad_rows(conn, user_id)
    rating = squad_strength(players) if len(players) == SQUAD_SIZE else None
    allowance = FriendlyService(conn).allowance(user_id)
    svc = LeagueService(conn)
    member = svc.member_of(user_id)
    league = None
    if member is not None:
        row = svc.league(member["league_id"])
        letter = row["tier"] if D.is_division(row["tier"]) else None
        previous = svc.previous_division(user_id, before_league_id=row["id"])
        league = {"id": row["id"], "name": row["name"], "status": row["status"], "tier": row["tier"], "division": letter,
                  "division_name": D.name(letter) if letter else f"{row['tier']} tier", "previous_division": previous,
                  "move": D.move(previous, letter)}
    f = due_fixture(conn, user_id) if made else None
    if not made:
        available, reason, nxt = False, TEAM_NOT_MADE, None
    elif f:
        available, reason, nxt = True, None, {"kind": "league", **f}
    else:
        division = D.division_of(rating)
        nxt = {"kind": "friendly", "division": division, "division_name": D.name(division)}
        available = allowance["left_today"] > 0
        reason = None if available else limit_message()
    if f:
        note = None
    elif league is None:
        note = "You are not in a league yet: join one to play league matches."
    elif league["status"] == "open":
        note = f"{league['name']} has not started yet: start the season on the League page to get your fixtures."
    elif league["status"] == "finished":
        note = f"Your season in {league['name']} is over: start the next season on the League page."
    else:
        note = "No league match of yours can be played right now."
    return {"team_made": made, "available": available, "reason": reason, "next": nxt, "league_note": note,
            "league": league, "team_rating": rating, "division_by_rating": D.division_of(rating) if rating is not None else None,
            "friendlies": allowance}


def press(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    """Simulate: the due league fixture through the live flow, otherwise a friendly against a bot of the division."""
    if not team_made(conn, user_id):
        raise Conflict(TEAM_NOT_MADE)
    f = due_fixture(conn, user_id)
    if f:
        from backend.services.live_service import LiveService
        state = LiveService(conn).start(f["fixture_id"], user_id)
        seed = conn.execute("SELECT seed FROM live_matches WHERE fixture_id = ?", (f["fixture_id"],)).fetchone()["seed"]
        return {"kind": "league", "fixture_id": f["fixture_id"], "seed": seed, "link": f"live.html?fixture={f['fixture_id']}",
                "state": state}
    from backend.services.friendly_service import FriendlyService
    svc = FriendlyService(conn)
    result = svc.play(user_id, svc.random_opponent(user_id), source="simulate")
    return {"kind": "friendly", "friendly_id": result["friendly_id"], "seed": result["seed"],
            "link": f"match.html?friendly={result['friendly_id']}", "result": result}
