"""
Leagues (Category C2 algorithms + Category A3 data).

Flow
  1. join_league   - a manager with a complete squad joins an OPEN league of his division (A-E, from his team
                     rating, backend/divisions.py). No open league -> a new one ("Division B, League 2").
  2. start_season  - any member starts it (or it starts by itself at 8 managers). Empty places are
                     filled with real clubs from the division's rating band (bots); a double round-robin is made.
  3. play_fixture  - a manager presses Play on his next match. Bot-v-bot matches of that matchday
                     are played at the same time. Both managers get a notification.
  4. standings     - 3 points a win, 1 a draw; ties broken by goal difference, goals scored, name.
  5. season end    - honours (a title in the league's division); retirements from the managers' squads; the whole
                     player pool ages and grows once per pool season (backend/pool.py, v6-C8c: bots and the market
                     too); then the season messages.
  6. new_season    - every manager is placed again by his current rating: promoted or relegated (with a message).

v6-C7d (chunk 7c): divisions replace the tiers Elite / Pro / Challenger; leagues made before keep their tier name.
Custom championships are removed: their old rows stay in the database, hidden.
"""
from __future__ import annotations

import json
import random
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from backend import config
from backend import divisions as D
from backend import pool
from backend.engine import simulate_match
from backend.services.errors import Conflict, Forbidden, NotFound
from backend.services.match_service import MatchService
from backend.services.squad_service import SQUAD_SIZE, squad_rows, squad_strength, get_lineup

LEAGUE_SIZE = 8
FANTASY_LEAGUE_STRENGTH = 7.0          # every team in a fantasy league plays on equal league footing
BOT_FORMATIONS = ["4-3-3", "4-4-2", "4-3-3", "3-5-2", "4-5-1"]


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def new_season_text(rating: float, was: Optional[float], division_name: str) -> str:
    """v6-C8b: "New season: your team rating is 68.6 (was 62.1, +6.5). You are in Division C." """
    if was is None:
        return f"New season: your team rating is {rating:.1f}. You are in {division_name}."
    diff = round(rating - was, 1)
    change = "no change" if diff == 0 else f"{diff:+.1f}"
    return f"New season: your team rating is {rating:.1f} (was {was:.1f}, {change}). You are in {division_name}."


def notify(conn, user_id: int, kind: str, text: str, link: Optional[str] = None) -> None:
    """Store a message (Messages, in-app only: email sending was removed in v6-C7d)."""
    conn.execute("INSERT INTO notifications(user_id, kind, text, link) VALUES (?, ?, ?, ?)",
                 (user_id, kind, text, link))


# ---------------------------------------------------------------- fixtures (circle method)
def double_round_robin(member_ids: List[int]) -> List[Tuple[int, int, int]]:
    """(matchday, home, away) for a double round-robin. Every pair meets twice, once at each ground;
    every team plays once per matchday; the second half mirrors the first with venues swapped."""
    teams: List[Optional[int]] = list(member_ids)
    if len(teams) % 2:
        teams.append(None)                     # bye
    n = len(teams)
    first_leg: List[Tuple[int, int, int]] = []
    for rnd in range(n - 1):
        for i in range(n // 2):
            a, b = teams[i], teams[n - 1 - i]
            if a is None or b is None:
                continue
            home_first = (rnd % 2 == 0) if i == 0 else ((rnd + i) % 2 == 0)
            first_leg.append((rnd + 1, a, b) if home_first else (rnd + 1, b, a))
        teams = [teams[0], teams[-1]] + teams[1:-1]       # rotate everybody except the first team
    second_leg = [(md + n - 1, away, home) for md, home, away in first_leg]
    return first_leg + second_leg


class LeagueService:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # -------------------------------------------------------------- lookups
    def member_of(self, user_id: int) -> Optional[sqlite3.Row]:
        """The manager's latest membership (his current league, or the season he just finished)."""
        return self.conn.execute("SELECT m.* FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
                                 "WHERE m.user_id = ? AND l.kind = 'league' ORDER BY m.id DESC LIMIT 1",
                                 (user_id,)).fetchone()

    def current_member(self, user_id: int) -> Optional[sqlite3.Row]:
        """Membership of an open or running league, if any."""
        return self.conn.execute("SELECT m.* FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
                                 "WHERE m.user_id = ? AND l.status != 'finished' AND l.kind = 'league' ORDER BY m.id DESC LIMIT 1",
                                 (user_id,)).fetchone()

    def membership_in(self, user_id: int, league_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM league_members WHERE user_id = ? AND league_id = ?",
                                 (user_id, league_id)).fetchone()

    def league(self, league_id: int) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM fantasy_leagues WHERE id = ?", (league_id,)).fetchone()
        if row is None:
            raise NotFound("League not found")
        return row

    def members(self, league_id: int) -> List[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM league_members WHERE league_id = ? ORDER BY id", (league_id,)).fetchall()

    def human_strength(self, user_id: int) -> float:
        return squad_strength(squad_rows(self.conn, user_id))

    # -------------------------------------------------------------- joining
    def join_league(self, user_id: int, previous: Optional[str] = None) -> Dict[str, Any]:
        """Place the manager by his current team rating. `previous`: his last season's division (new_season), for
        the promotion or relegation message."""
        if self.current_member(user_id):
            raise Conflict("You are already in a league")
        squad = squad_rows(self.conn, user_id)
        if len(squad) != SQUAD_SIZE:
            raise Conflict("Complete your 16-player squad before joining a league")
        user = self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        rating = squad_strength(squad)
        division = D.division_of(rating)
        open_league = self.conn.execute(
            "SELECT l.id FROM fantasy_leagues l WHERE l.status = 'open' AND l.kind = 'league' AND l.tier = ? AND "
            "(SELECT COUNT(*) FROM league_members m WHERE m.league_id = l.id) < ? ORDER BY l.id LIMIT 1",
            (division, LEAGUE_SIZE)).fetchone()
        if open_league:
            league_id = open_league["id"]
        else:
            number = self.conn.execute("SELECT COUNT(*) FROM fantasy_leagues WHERE kind = 'league' AND tier = ?",
                                       (division,)).fetchone()[0] + 1
            cur = self.conn.execute("INSERT INTO fantasy_leagues(name, tier, status) VALUES (?, ?, 'open')",
                                    (f"{D.name(division)}, League {number}", division))
            league_id = cur.lastrowid
        self.conn.execute("INSERT INTO league_members(league_id, user_id, display_name, pool_season) VALUES (?, ?, ?, ?)",
                          (league_id, user_id, user["club_name"], pool.current(self.conn)))   # v6-C8c: his season start
        name = self.league(league_id)["name"]
        moved = D.move(previous, division)
        if moved in ("up", "down"):
            word, way = ("Promoted", "up") if moved == "up" else ("Relegated", "down")
            notify(self.conn, user_id, "division",
                   f"{word} to {D.name(division)}: you move {way} from {D.name(previous)} to {D.name(division)} "
                   f"(team rating {rating:.1f}).", "league.html")
        notify(self.conn, user_id, "league", f"You joined {name} (team rating {rating:.1f}). "
               "Start the season when you are ready.", "league.html")
        for m in self.members(league_id):
            if m["user_id"] and m["user_id"] != user_id:
                notify(self.conn, m["user_id"], "league", f"{user['club_name']} joined {name}.", "league.html")
        self.conn.commit()
        if len(self.members(league_id)) >= LEAGUE_SIZE:
            self.start_season(league_id, user_id)
        return self.view(user_id)

    # -------------------------------------------------------------- starting
    def start_season(self, league_id: int, user_id: int) -> Dict[str, Any]:
        league = self.league(league_id)
        if self.membership_in(user_id, league_id) is None:
            raise Forbidden("Only a member of this league can start it")
        if league["status"] != "open":
            raise Conflict("The season has already started")
        members = self.members(league_id)
        humans = [m for m in members if m["user_id"]]

        needed = LEAGUE_SIZE - len(members)
        if needed > 0:
            if D.is_division(league["tier"]):
                # Bots: real clubs drawn again for every league from the division's rating band (seeded by league).
                picks = D.bots_for(self.conn, league["tier"], needed, seed=league_id)
            else:
                # A league made before divisions: the old way, clubs closest to the managers' average strength.
                target = sum(self.human_strength(m["user_id"]) for m in humans) / len(humans)
                clubs = self.conn.execute("SELECT id, name, avg_overall FROM teams").fetchall()
                nearest = sorted(clubs, key=lambda c: (abs(c["avg_overall"] - target), c["id"]))[:max(needed * 3, needed)]
                picks = random.Random(league_id).sample(nearest, needed)
            for club in picks:
                self.conn.execute("INSERT INTO league_members(league_id, bot_team_id, display_name) VALUES (?, ?, ?)",
                                  (league_id, club["id"], club["name"]))
        ids = [m["id"] for m in self.members(league_id)]
        random.Random(league_id * 7919).shuffle(ids)
        self.conn.executemany("INSERT INTO fixtures(league_id, matchday, home_member_id, away_member_id) VALUES (?, ?, ?, ?)",
                              [(league_id, md, h, a) for md, h, a in double_round_robin(ids)])
        self.conn.execute("UPDATE fantasy_leagues SET status = 'active', pool_season = ? WHERE id = ?",
                          (pool.current(self.conn), league_id))            # v6-C8c: the pool season it plays in
        for m in humans:
            notify(self.conn, m["user_id"], "season", f"The season in {league['name']} has started: "
                   f"{2 * (LEAGUE_SIZE - 1)} matchdays. Set your lineup and play matchday 1!", "league.html")
        self.conn.commit()
        return self.view(user_id)

    # -------------------------------------------------------------- teams for the engine
    def engine_side(self, member: sqlite3.Row, matchday: int):
        """(engine team dict, Tactics) for a league member, with every starter's slot and lane set
        exactly as the UI shows them (formation.assign, or the coach's own slot order once saved from the pitch)."""
        from backend import formation as F
        from backend.tactics import Tactics, bot_style, style_tactics
        team = self.engine_team(member, matchday)
        fm = "-".join(str(x) for x in team["formation"])
        lineup = get_lineup(self.conn, member["user_id"]) if member["user_id"] else None
        if lineup is not None and lineup["slot_order"]:
            # v6-C2 Part B: the coach placed every player himself (slot order saved from the pitch). Only slot and
            # lane come from that order; the engine's starter order (role, overall) is unchanged.
            by_id = {p["id"]: p for p in team["starters"]}
            placed = F.assign_in_order(fm, [by_id[i] for i in lineup["starter_ids"]])
        else:
            placed = F.assign(fm, team["starters"])
        for a in placed:
            a["player"]["slot"], a["player"]["lane"] = a["slot"], a["lane"]
        if lineup is not None:
            tactics = Tactics.from_dict(lineup["tactics"]).for_formation(fm)
        else:
            tactics = style_tactics(bot_style(member["bot_team_id"]), fm)
        return team, tactics

    def engine_team(self, member: sqlite3.Row, bot_formation_seed: int) -> Dict[str, Any]:
        if member["user_id"]:
            lineup = get_lineup(self.conn, member["user_id"])
            by_id = {p["id"]: p for p in lineup["players"]}
            order = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Attacker": 3}
            starters = sorted((by_id[i] for i in lineup["starter_ids"]), key=lambda p: (order[p["role"]], -p["overall"]))
            bench = [p for p in lineup["players"] if p["id"] not in set(lineup["starter_ids"])]
            d, m, a = (int(x) for x in lineup["formation"].split("-"))
            as_engine = lambda p, starter: {**p, "aggression": bool(p["aggression"]), "injury_prone": bool(p["injury_prone"]),
                                           "conduct": bool(p["conduct"]), "is_starter": starter}
            return {"name": member["display_name"], "formation": (d, m, a), "league_strength": FANTASY_LEAGUE_STRENGTH,
                    "coach_rating": 7.0, "starters": [as_engine(p, True) for p in starters],
                    "bench": [as_engine(p, False) for p in bench]}
        from backend.services.tactics_service import bot_formation
        formation = bot_formation(member["bot_team_id"])
        team = MatchService(self.conn).build_team(member["bot_team_id"], formation)
        team["name"] = member["display_name"]
        team["league_strength"] = FANTASY_LEAGUE_STRENGTH
        return team

    def setup(self, fixture: sqlite3.Row, seed: int) -> Dict[str, Any]:
        """Everything the engine needs for a fixture: both sides (with slots and tactics) and the referee.
        Stored with a live match so that replays always use the same setup."""
        home = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (fixture["home_member_id"],)).fetchone()
        away = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (fixture["away_member_id"],)).fetchone()
        referees = self.conn.execute("SELECT * FROM referees ORDER BY id").fetchall()
        ref = random.Random(seed).choice(referees)
        home_team, home_tactics = self.engine_side(home, fixture["matchday"])
        away_team, away_tactics = self.engine_side(away, fixture["matchday"])
        return {"home": home_team, "away": away_team, "home_tactics": home_tactics.to_dict(),
                "away_tactics": away_tactics.to_dict(),
                "referee": {"id": ref["id"], "name": ref["name"], "rating": ref["rating"], "patience": bool(ref["patience"])}}

    def _simulate(self, fixture: sqlite3.Row) -> Dict[str, Any]:
        """Play a fixture and store it. If another request stored it first, return that stored result."""
        from backend.db.database import fit_thresholds
        seed = random.SystemRandom().randint(1, 10_000_000)
        st = self.setup(fixture, seed)
        result = simulate_match(st["home"], st["away"], st["referee"], seed, home_tactics=st["home_tactics"],
                                away_tactics=st["away_tactics"], fit_thresholds=fit_thresholds(self.conn))
        # log first, then store: both are in one transaction, so a lost compare-and-swap rolls the log back too
        self.log_pre_match(fixture, st, result)
        stored = self.store_result(fixture, result, seed, st)
        if stored is None:                                   # lost the race: someone else played it
            return self.stored_result(fixture["id"])
        return stored

    def stored_result(self, fixture_id: int) -> Dict[str, Any]:
        row = self.conn.execute("SELECT result_json FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        result = json.loads(row["result_json"]) if row and row["result_json"] else {}
        result["already_played"] = True
        return result

    def store_result(self, fixture: sqlite3.Row, result: Dict[str, Any], seed: int, st: Dict[str, Any]) -> Dict[str, Any]:
        """Save a finished match on its fixture and notify the managers (instant and live matches alike)."""
        home = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (fixture["home_member_id"],)).fetchone()
        away = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (fixture["away_member_id"],)).fetchone()
        result["meta"] = {"referee": st["referee"],
                          "fixture": {"id": fixture["id"], "matchday": fixture["matchday"], "league_id": fixture["league_id"]}}
        # Compare-and-swap: only a fixture that is still scheduled can be stored, so a double submission
        # (double click, two tabs) can never produce two results or two notifications.
        cur = self.conn.execute("UPDATE fixtures SET status = 'played', home_score = ?, away_score = ?, seed = ?, "
                                "result_json = ?, played_at = CURRENT_TIMESTAMP, home_tactics = ?, away_tactics = ? "
                                "WHERE id = ? AND status = 'scheduled'",
                                (result["score"]["home"], result["score"]["away"], seed, json.dumps(result),
                                 json.dumps(st["home_tactics"]), json.dumps(st["away_tactics"]), fixture["id"]))
        if cur.rowcount != 1:
            self.conn.rollback()
            return None
        for me, opp, mine, theirs in ((home, away, result["score"]["home"], result["score"]["away"]),
                                      (away, home, result["score"]["away"], result["score"]["home"])):
            if me["user_id"]:
                verdict = "won" if mine > theirs else "lost" if mine < theirs else "drew"
                # The stored link keeps the form every result message has had since v6 (older messages and the
                # double-submission test use it). The Simulation page is gone (v6-C7d): pages open the link's `href`,
                # match.html?fixture=N (services/messages.page_for).
                notify(self.conn, me["user_id"], "result",
                       f"You {verdict} {mine}-{theirs} against {opp['display_name']} (matchday {fixture['matchday']}).",
                       f"simulation.html?fixture={fixture['id']}")
                outcome = "W" if mine > theirs else "L" if mine < theirs else "D"
                self.conn.execute("UPDATE tactical_decisions SET outcome = ? WHERE fixture_id = ? AND user_id = ?",
                                  (outcome, fixture["id"], me["user_id"]))
        # v6-C8b: the match is over, so its live pauses are read (and Messages > Live no longer lists them)
        self.conn.execute("UPDATE notifications SET is_read = 1 WHERE kind = 'live' AND is_read = 0 AND link LIKE ?",
                          (f"live.html?fixture={fixture['id']}&%",))
        return result

    def log_pre_match(self, fixture: sqlite3.Row, st: Dict[str, Any], result: Dict[str, Any]) -> None:
        """Decision log: the tactics each manager chose before kickoff (phase 'pre')."""
        for side, member_id in (("home", fixture["home_member_id"]), ("away", fixture["away_member_id"])):
            m = self.conn.execute("SELECT user_id FROM league_members WHERE id = ?", (member_id,)).fetchone()
            if m and m["user_id"]:
                other = "away" if side == "home" else "home"
                self.conn.execute(
                    "INSERT OR IGNORE INTO tactical_decisions(user_id, fixture_id, phase, minute, score_for, score_against, "
                    "tactics_before, tactics_after, opponent_style) VALUES (?, ?, 'pre', 0, 0, 0, NULL, ?, ?)",
                    (m["user_id"], fixture["id"], json.dumps(st[f"{side}_tactics"]),
                     result.get("styles", {}).get(other, "balanced")))

    # -------------------------------------------------------------- playing
    def check_playable(self, fixture_id: int, user_id: int):
        fixture = self.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        if fixture is None or self.league(fixture["league_id"])["kind"] != "league":
            raise NotFound("Fixture not found")                 # old championship fixtures stay hidden (v6-C7d)
        member = self.membership_in(user_id, fixture["league_id"])
        if member is None or member["id"] not in (fixture["home_member_id"], fixture["away_member_id"]):
            raise Forbidden("You can only play your own matches")
        if fixture["status"] == "played":
            raise Conflict("This match has already been played")
        if self.league(fixture["league_id"])["status"] != "active":
            raise Conflict("The season has not started")
        earlier = self.conn.execute(
            "SELECT MIN(matchday) AS md FROM fixtures WHERE league_id = ? AND status = 'scheduled' AND matchday < ? "
            "AND (home_member_id = ? OR away_member_id = ?)",
            (fixture["league_id"], fixture["matchday"], member["id"], member["id"])).fetchone()["md"]
        if earlier is not None:
            raise Conflict(f"Play your matchday {earlier} match first")
        if len(squad_rows(self.conn, user_id)) != SQUAD_SIZE:
            raise Conflict("Your squad is incomplete")
        return fixture, member

    def play_fixture(self, fixture_id: int, user_id: int) -> Dict[str, Any]:
        fixture, _ = self.check_playable(fixture_id, user_id)
        from backend.services.live_service import LiveService
        LiveService(self.conn).block_if_live(fixture_id)
        result = self._simulate(fixture)
        self.after_match(fixture)
        result["fixture_id"] = fixture_id
        return result

    def play_or_stored(self, fixture_id: int, user_id: int) -> Dict[str, Any]:
        """Idempotent play: an already played fixture of the manager's returns its stored result (200)."""
        f = self.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        if f is not None and f["status"] == "played" and self.league(f["league_id"])["kind"] == "league":
            member = self.membership_in(user_id, f["league_id"])
            if member is not None and member["id"] in (f["home_member_id"], f["away_member_id"]):
                result = self.stored_result(fixture_id)
                result["fixture_id"] = fixture_id
                return result
        return self.play_fixture(fixture_id, user_id)

    def after_match(self, fixture: sqlite3.Row) -> None:
        """Bot-v-bot matches up to this matchday are played along with it; the season may end."""
        bots_only = self.conn.execute(
            "SELECT f.* FROM fixtures f JOIN league_members h ON h.id = f.home_member_id "
            "JOIN league_members a ON a.id = f.away_member_id WHERE f.league_id = ? AND f.status = 'scheduled' "
            "AND f.matchday <= ? AND h.user_id IS NULL AND a.user_id IS NULL ORDER BY f.matchday, f.id",
            (fixture["league_id"], fixture["matchday"])).fetchall()
        for f in bots_only:
            self._simulate(f)
        self._finish_if_done(fixture["league_id"])
        self.conn.commit()

    def _finish_if_done(self, league_id: int) -> None:
        left = self.conn.execute("SELECT COUNT(*) FROM fixtures WHERE league_id = ? AND status = 'scheduled'",
                                 (league_id,)).fetchone()[0]
        if left:
            return
        cur = self.conn.execute("UPDATE fantasy_leagues SET status = 'finished' WHERE id = ? AND status != 'finished'",
                                (league_id,))
        if cur.rowcount != 1:
            return                                        # finished by another request already
        table = self.standings(league_id)
        champion = table[0]["name"]
        league = self.league(league_id)
        members = {row["user_id"]: self.membership_in(row["user_id"], league_id) for row in table if row["user_id"]}
        # The rating each team started the season with (v6-C8b), from the pool's values in the manager's season start
        # (v6-C8c): the squad has been locked since he joined, so these are the players he started with.
        started = {uid: self.start_rating(uid, m) for uid, m in members.items()}
        self.record_season(league_id, started)
        # Retirements are drawn on the ages the players had during the season, before the pool moves on.
        retiring = {uid: self.retirements(league, uid, m, started[uid]) for uid, m in members.items()}
        if league["pool_season"] is None or league["pool_season"] >= pool.current(self.conn):
            # v6-C8c: the first league of this pool season to finish ends it for the whole pool (bots, market, squads)
            pool.end_season(self.conn, self.pool_stats(league_id), self.pool_divisions(league, started), seed=league_id)
        for uid, m in members.items():
            self.apply_retirements(uid, retiring[uid])
            self.development_message(league, uid, m, started[uid], retiring[uid])
        for row in table:                                 # the season message last: it is the newest one
            if row["user_id"]:
                pos = row["position"]
                text = (f"Champions! {row['name']} won {self.league(league_id)['name']}. The title is in your trophy cabinet."
                        if pos == 1 else f"Season over! {champion} are champions. You finished {ordinal(pos)}.")
                notify(self.conn, row["user_id"], "season", text, "league.html")

    # -------------------------------------------------------------- honours
    def record_season(self, league_id: int, started: Optional[Dict[int, float]] = None) -> None:
        """Save each human manager's final position (idempotent: one row per manager per league). `started` (v6-C8b):
        each manager's team rating at the season start; None when it is not known (seasons backfilled later)."""
        league = self.league(league_id)
        table = self.standings(league_id)
        division = league["tier"] if D.is_division(league["tier"]) else None      # old tiers: no division
        for row in table:
            if row["user_id"]:
                self.conn.execute(
                    "INSERT OR IGNORE INTO season_records(user_id, league_id, league_name, tier, club_name, position, clubs,"
                    " played, won, drawn, lost, goals_for, goals_against, points, champion, division, rating_at_season_start)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (row["user_id"], league_id, league["name"], league["tier"], row["name"], row["position"], len(table),
                     row["p"], row["w"], row["d"], row["l"], row["gf"], row["ga"], row["pts"], int(row["position"] == 1),
                     division, (started or {}).get(row["user_id"])))

    def backfill_season_records(self) -> None:
        for league in self.conn.execute("SELECT id FROM fantasy_leagues WHERE status = 'finished' AND kind = 'league'").fetchall():
            self.record_season(league["id"])
        self.conn.commit()

    def achievements(self, user_id: int) -> Dict[str, Any]:
        records = [dict(r) for r in self.conn.execute(
            "SELECT * FROM season_records WHERE user_id = ? ORDER BY id DESC", (user_id,))]
        total = lambda key: sum(r[key] for r in records)
        played = total("played")
        summary = {
            "seasons": len(records), "titles": sum(r["champion"] for r in records),
            "podiums": sum(r["position"] <= 3 for r in records),
            "best_finish": min((r["position"] for r in records), default=None),
            "played": played, "won": total("won"), "drawn": total("drawn"), "lost": total("lost"),
            "goals_for": total("goals_for"), "goals_against": total("goals_against"), "points": total("points"),
            "win_rate": round(100 * total("won") / played) if played else 0,
            **self.title_points(records),
        }
        def badge(key, icon, name, description, earned_in):
            hit = [r for r in records if earned_in(r)]
            return {"id": key, "icon": icon, "name": name, "description": description, "earned": bool(hit),
                    "times": len(hit), "first": hit[-1]["league_name"] if hit else None}
        badges = [
            badge("debut", "🎽", "First season", "Finish a season", lambda r: True),
            badge("champion", "🏆", "Champion", "Win a league", lambda r: r["champion"]),
            badge("division_a", "👑", "Division A champion", "Win a Division A league",
                  lambda r: r["champion"] and r.get("division") == "A"),
            badge("podium", "🥉", "Podium", "Finish in the top 3", lambda r: r["position"] <= 3),
            badge("unbeaten", "🛡️", "Unbeaten", "Go a whole season without losing", lambda r: r["lost"] == 0),
            badge("goals", "⚽", "Goal machine", "Score 30 goals in a season", lambda r: r["goals_for"] >= 30),
            badge("wall", "🧱", "Iron defence", "Concede 12 goals or fewer in a season", lambda r: r["goals_against"] <= 12),
        ]
        return {"summary": summary, "seasons": records, "badges": badges}

    @staticmethod
    def title_points(records: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Titles per division and their weighted total (DIVISION_TITLE_POINTS, GUESS: A 5 ... E 1).
        Titles won in the old tiers (before divisions) are listed apart, with their tier name and no points."""
        per = []
        for letter in D.LETTERS:
            n = sum(1 for r in records if r["champion"] and r.get("division") == letter)
            each = config.DIVISION_TITLE_POINTS[letter]
            per.append({"division": letter, "name": D.name(letter), "titles": n, "points_each": each, "points": n * each})
        total = sum(d["points"] for d in per)
        pts = lambda n: f"{n} pt" if n == 1 else f"{n} pts"
        parts = [f"{d['name']} titles: {d['titles']} ({pts(d['points'])})" for d in per if d["titles"]]
        earlier: Dict[str, int] = {}
        for r in records:
            if r["champion"] and not D.is_division(r.get("division")):
                earlier[r["tier"]] = earlier.get(r["tier"], 0) + 1
        return {"division_titles": per, "title_points": total,
                "titles_text": ", ".join(parts + [f"total {pts(total)}"]) if parts else "No division titles yet",
                "earlier_titles": [{"tier": t, "titles": n} for t, n in earlier.items()]}

    def previous_division(self, user_id: int, before_league_id: Optional[int] = None) -> Optional[str]:
        """The division of the manager's league before `before_league_id` (or of his latest league): None when that
        league was in the old tiers or there is none. Ordered by his memberships, not by league id: at a new season
        he may join an open league that was made before his last one."""
        sql = ("SELECT l.tier FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
               "WHERE m.user_id = ? AND l.kind = 'league'")
        args: List[Any] = [user_id]
        if before_league_id is not None:
            sql += " AND m.id < (SELECT MIN(id) FROM league_members WHERE user_id = ? AND league_id = ?)"
            args += [user_id, before_league_id]
        row = self.conn.execute(sql + " ORDER BY m.id DESC LIMIT 1", args).fetchone()
        return row["tier"] if row and D.is_division(row["tier"]) else None

    def new_season(self, user_id: int) -> Dict[str, Any]:
        """Every manager is placed again at the start of a new season, by his current team rating (growth and his
        own signings change it): promoted, relegated or in the same division.

        v6-C8b: a message gives the rating the new season starts with, the one the last season started with (stored
        in its season record) and the division: "New season: your team rating is 68.6 (was 62.1, +6.5). You are in
        Division C." Without a stored rating for the last season the "(was ...)" part is left out."""
        if self.current_member(user_id):
            raise Conflict("Finish your current season first")
        if self.member_of(user_id) is None:
            raise Conflict("Join your first league from the squad page")
        last = self.conn.execute("SELECT rating_at_season_start FROM season_records WHERE user_id = ? ORDER BY id DESC "
                                 "LIMIT 1", (user_id,)).fetchone()
        view = self.join_league(user_id, previous=self.previous_division(user_id))
        notify(self.conn, user_id, "season", new_season_text(view["team_rating"], last[0] if last else None,
                                                             view["league"]["division_name"]), "squad.html")
        self.conn.commit()
        return view

    # -------------------------------------------------------------- growth (v6-C7d, chunk 7c Part 4)
    def season_stats(self, league_id: int, member_id: int) -> Dict[tuple, Dict[str, int]]:
        """League goals, assists and minutes of the manager's players in this season, from the stored matches.
        The engine names players, so they are matched on (name, role, shirt number)."""
        stats: Dict[tuple, Dict[str, int]] = {}
        for f in self.conn.execute("SELECT home_member_id, result_json FROM fixtures WHERE league_id = ? AND status = 'played' "
                                   "AND (home_member_id = ? OR away_member_id = ?)", (league_id, member_id, member_id)):
            result = json.loads(f["result_json"]) if f["result_json"] else {}
            side = "home" if f["home_member_id"] == member_id else "away"
            for p in result.get("teams", {}).get(side, {}).get("players", []):
                s = stats.setdefault((p["name"], p["role"], p["shirt_number"]), {"goals": 0, "assists": 0, "minutes": 0})
                s["goals"] += p.get("goals", 0)
                s["assists"] += p.get("assists", 0)
                s["minutes"] += p.get("minutes_played", 0)
        return stats

    # -------------------------------------------------------------- the pool at the season end (v6-C8c)
    def season_division(self, league: sqlite3.Row, start_rating: float) -> str:
        """The division a manager's season counts in for growth: the league's, or for a league made before divisions
        the one his starting rating falls in (as in v6-C7d)."""
        return league["tier"] if D.is_division(league["tier"]) else D.division_of(start_rating)

    def start_rating(self, user_id: int, member: sqlite3.Row) -> float:
        """The manager's team rating at his season start: his squad (locked since he joined) on the pool's values of
        the pool season he joined in. With one manager that is today's rating until the season ends."""
        players = squad_rows(self.conn, user_id)
        then = pool.values_at(self.conn, member["pool_season"], (p["id"] for p in players))
        return squad_strength([{**p, "overall": then.get(p["id"], (p["overall"],))[0]} for p in players])

    def pool_stats(self, league_id: int) -> Dict[int, Dict[str, int]]:
        """League goals, assists and minutes per pool player in this league's season: every club's players (a
        manager's squad, a bot's real club) matched from the stored matches on (name, role, shirt number)."""
        out: Dict[int, Dict[str, int]] = {}
        for m in self.members(league_id):
            by_key = {(p["name"], p["role"], p["shirt_number"]): p["id"] for p in self.club_players(m)}
            for key, s in self.season_stats(league_id, m["id"]).items():
                pid = by_key.get(key)
                if pid is None:
                    continue
                total = out.setdefault(pid, {"goals": 0, "assists": 0, "minutes": 0})
                for k in total:
                    total[k] += s.get(k, 0)
        return out

    def pool_divisions(self, league: sqlite3.Row, started: Dict[int, float]) -> Dict[int, Optional[str]]:
        """{player_id: division} for the players of the league's clubs: its division (bots of a league made before
        divisions have none; its managers' players count in their own, as before)."""
        out: Dict[int, Optional[str]] = {}
        letter = league["tier"] if D.is_division(league["tier"]) else None
        for m in self.members(league["id"]):
            division = letter if letter or not m["user_id"] else self.season_division(league, started.get(m["user_id"], 0.0))
            for p in self.club_players(m):
                out.setdefault(p["id"], division)
        return out

    def club_players(self, member: sqlite3.Row) -> List[Dict[str, Any]]:
        """A league member's players on the pool's current values: a manager's squad or a bot's real club."""
        if member["user_id"]:
            return squad_rows(self.conn, member["user_id"])
        return [dict(r) for r in self.conn.execute(
            "SELECT id, name, role, shirt_number, overall, age, base_overall, base_age FROM players WHERE team_id = ? "
            "ORDER BY id", (member["bot_team_id"],))]

    def retirements(self, league: sqlite3.Row, user_id: int, member: sqlite3.Row, start: float) -> List[tuple]:
        """Who leaves the manager's squad at this season end: a player of 36 or more may retire (backend/growth.py),
        drawn on his overall and age during the season. Seeded per league and manager, so it is reproducible.
        Retirement is a squad matter only: the player stays in the pool and in his real club."""
        from backend import growth as G
        players = squad_rows(self.conn, user_id)
        then = pool.values_at(self.conn, member["pool_season"], (p["id"] for p in players))
        stats = self.season_stats(league["id"], member["id"])
        division = self.season_division(league, start)
        rng = random.Random(f"growth:{league['id']}:{user_id}")
        out = []
        for p in sorted(players, key=lambda p: p["id"]):
            overall, age = then.get(p["id"], (p["overall"], p["age"]))
            ch = G.season_change(overall, age, stats.get((p["name"], p["role"], p["shirt_number"])), division, rng)
            if ch["retires"]:
                out.append(({**p, "age": age}, ch))
        return out

    def apply_retirements(self, user_id: int, retiring: List[tuple]) -> None:
        """A retired player leaves the squad, his bought price goes back to the budget as a sale would, and the saved
        lineup is cleared as after any squad change."""
        for p, _ in retiring:
            self.conn.execute("DELETE FROM squad_players WHERE user_id = ? AND player_id = ?", (user_id, p["id"]))
            self.conn.execute("UPDATE users SET budget = ROUND(budget + ?, 1) WHERE id = ?", (p["bought_price"], user_id))
        if retiring:
            self.conn.execute("DELETE FROM lineups WHERE user_id = ?", (user_id,))

    def development_message(self, league: sqlite3.Row, user_id: int, member: sqlite3.Row, start: float,
                            retiring: List[tuple]) -> None:
        """One message per retirement and one summary: the team rating from the season start to now, the biggest
        risers and fallers since the season start, and whether the pool is a year older since then."""
        for p, ch in retiring:
            notify(self.conn, user_id, "season",
                   f"{p['name']} ({ch['age']}) retired at the end of the season. His {p['bought_price']:.1f}M went back "
                   "to your budget: sign a replacement and save your lineup before the next season.", "squad.html")
        players = squad_rows(self.conn, user_id)
        then = pool.values_at(self.conn, member["pool_season"], (p["id"] for p in players))
        moves = [(p, round(p["overall"] - then.get(p["id"], (p["overall"],))[0], 1)) for p in players]
        risers = sorted((m for m in moves if m[1] > 0), key=lambda m: (-m[1], m[0]["id"]))[:2]
        fallers = sorted((m for m in moves if m[1] < 0), key=lambda m: (m[1], m[0]["id"]))[:2]
        older = (member["pool_season"] or 0) < pool.current(self.conn)
        text = (f"Season development ({D.name(self.season_division(league, start))}): your team rating went from "
                f"{start:.1f} to {squad_strength(players):.1f}. "
                + ("Up: " + ", ".join(f"{p['name']} {d:+.1f}" for p, d in risers) + ". " if risers else "")
                + ("Down: " + ", ".join(f"{p['name']} {d:+.1f}" for p, d in fallers) + ". " if fallers else "")
                + ("Every player in the game is a year older, the bot clubs and the market included." if older else ""))
        notify(self.conn, user_id, "season", text.strip(), "squad.html")

    # -------------------------------------------------------------- reading
    def rules_for(self, league_id: int) -> Dict[str, Any]:
        """3/1/0 and goal difference, goals, name for every league (custom championship rules are gone, v6-C7d)."""
        from backend.standings_engine import LEAGUE_RULES
        return LEAGUE_RULES

    def standings(self, league_id: int) -> List[Dict[str, Any]]:
        """The table, from the shared standings engine (tier leagues: 3/1/0, goal difference, goals, name)."""
        from backend.standings_engine import rank
        teams = [{"id": m["id"], "member_id": m["id"], "name": m["display_name"], "user_id": m["user_id"],
                  "is_bot": m["user_id"] is None} for m in self.members(league_id)]
        played = self.conn.execute("SELECT home_member_id, away_member_id, home_score, away_score FROM fixtures "
                                   "WHERE league_id = ? AND status = 'played' ORDER BY matchday, id", (league_id,)).fetchall()
        table = rank(teams, [tuple(r) for r in played], self.rules_for(league_id))
        for r in table:
            r.pop("id", None)
        return table

    def fixtures(self, league_id: int) -> List[Dict[str, Any]]:
        return [{"id": f["id"], "matchday": f["matchday"], "status": f["status"], "home": f["home_name"],
                 "away": f["away_name"], "home_member_id": f["home_member_id"], "away_member_id": f["away_member_id"],
                 "home_score": f["home_score"], "away_score": f["away_score"]}
                for f in self.conn.execute(
                    "SELECT f.*, h.display_name AS home_name, a.display_name AS away_name FROM fixtures f "
                    "JOIN league_members h ON h.id = f.home_member_id JOIN league_members a ON a.id = f.away_member_id "
                    "WHERE f.league_id = ? ORDER BY f.matchday, f.id", (league_id,))]

    def view(self, user_id: int) -> Dict[str, Any]:
        member = self.member_of(user_id)
        if member is None:
            return {"league": None}
        league = self.league(member["league_id"])
        fixtures = self.fixtures(league["id"])
        mine = [f for f in fixtures if member["id"] in (f["home_member_id"], f["away_member_id"])]
        next_fixture = next((f for f in mine if f["status"] == "scheduled"), None)
        if next_fixture:
            opp_id = next_fixture["away_member_id"] if next_fixture["home_member_id"] == member["id"] else next_fixture["home_member_id"]
            opp = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (opp_id,)).fetchone()
            live = self.conn.execute("SELECT user_id, status FROM live_matches WHERE fixture_id = ?",
                                     (next_fixture["id"],)).fetchone()
            next_fixture = {**next_fixture, "opponent": opp["display_name"], "opponent_is_bot": opp["user_id"] is None,
                            "venue": "home" if next_fixture["home_member_id"] == member["id"] else "away",
                            "live": (live["status"] == "running" and live["user_id"] == user_id) if live else False}
        played = sum(1 for f in mine if f["status"] == "played")
        my_record = None
        if league["status"] == "finished":
            row = self.conn.execute("SELECT * FROM season_records WHERE user_id = ? AND league_id = ?",
                                    (user_id, league["id"])).fetchone()
            my_record = dict(row) if row else None
        letter = league["tier"] if D.is_division(league["tier"]) else None
        previous = self.previous_division(user_id, before_league_id=league["id"])
        clubs = D.club_ratings(self.conn)
        members = self.members(league["id"])
        rating = {m["id"]: (self.human_strength(m["user_id"]) if m["user_id"] else clubs.get(m["bot_team_id"]))
                  for m in members}
        known = [r for r in rating.values() if r is not None]
        return {
            "league": {"id": league["id"], "name": league["name"], "tier": league["tier"], "status": league["status"],
                       "size": LEAGUE_SIZE, "matchdays": 2 * (LEAGUE_SIZE - 1), "my_played": played,
                       "division": letter, "division_name": D.name(letter) if letter else f"{league['tier']} tier",
                       "previous_division": previous, "move": D.move(previous, letter),
                       "average_rating": round(sum(known) / len(known), 1) if known else None},
            "team_rating": self.human_strength(user_id),
            "divisions": D.overview(self.conn),
            "my_record": my_record,
            "my_member_id": member["id"],
            "members": [{"id": m["id"], "name": m["display_name"], "is_bot": m["user_id"] is None,
                         "is_you": m["id"] == member["id"], "rating": rating[m["id"]]} for m in members],
            "standings": self.standings(league["id"]),
            "fixtures": fixtures,
            "next_fixture": next_fixture,
        }

    def club_view(self, user_id: int, member_id: int) -> Dict[str, Any]:
        """A computer club of the manager's league, or his own team (v6-C8c): its players on the pool's values, each
        with his change since the season start (the pool season the league's season started in), the club rating
        (best XI average) now and then, and the players it averages."""
        from backend.services.squad_service import best_xi
        m = self.conn.execute("SELECT * FROM league_members WHERE id = ?", (member_id,)).fetchone()
        if m is None or self.league(m["league_id"])["kind"] != "league":
            raise NotFound("Club not found")
        if self.membership_in(user_id, m["league_id"]) is None:
            raise Forbidden("This club plays in another league")
        if m["user_id"] and m["user_id"] != user_id:
            raise Forbidden("Only the computer clubs and your own team can be opened")
        league = self.league(m["league_id"])
        start = league["pool_season"]
        if start is None or league["status"] == "open":
            start = pool.current(self.conn)                 # not started yet: nothing has changed since its start
        players = self.club_players(m)
        then = pool.values_at(self.conn, start, (p["id"] for p in players))
        order = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Attacker": 3}
        best = set(best_xi(players))
        rows = []
        for p in players:
            overall, age = then.get(p["id"], (p["overall"], p["age"]))
            rows.append({"id": p["id"], "name": p["name"], "role": p["role"], "age": p["age"], "age_change": p["age"] - age,
                         "overall": p["overall"], "season_change": round(p["overall"] - overall, 1),
                         "base_overall": p.get("base_overall") if p.get("base_overall") is not None else p["overall"],
                         "in_best_xi": p["id"] in best})
        rows.sort(key=lambda r: (order.get(r["role"], 9), -r["overall"], r["id"]))
        now = squad_strength(players)
        before = squad_strength([{**p, "overall": then.get(p["id"], (p["overall"],))[0]} for p in players])
        return {"member_id": m["id"], "name": m["display_name"], "is_bot": m["user_id"] is None,
                "is_you": m["user_id"] == user_id, "league": league["name"], "league_status": league["status"],
                "rating": now, "rating_at_season_start": before, "change": round(now - before, 1),
                "season_started_in": start, "pool_season": pool.current(self.conn), "players": rows}

    def fixture_result(self, fixture_id: int, user_id: int) -> Dict[str, Any]:
        f = self.conn.execute("SELECT * FROM fixtures WHERE id = ?", (fixture_id,)).fetchone()
        if f is None or self.league(f["league_id"])["kind"] != "league":
            raise NotFound("Fixture not found")                 # old championship matches stay hidden (v6-C7d)
        if self.membership_in(user_id, f["league_id"]) is None:
            raise Forbidden("This match belongs to another league")
        if f["status"] != "played":
            raise Conflict("This match has not been played yet")
        result = json.loads(f["result_json"])
        result["fixture_id"] = fixture_id
        return result
