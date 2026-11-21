"""
Squad building and lineups (Category A2).

Rules (Fantasy-Premier-League style, players can be owned by many managers):
  * 100.0M budget, exactly 16 players: 2 goalkeepers, 5 defenders, 5 midfielders, 4 attackers
    (enough for every formation the site offers, with a bench player for each role)
  * at most 3 players from the same real club
  * buying and selling is free until you join a league; the squad is locked during a season and
    unlocks again when the season ends (the transfer market with moving prices comes later)
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional

from backend import config
from backend import pool
from backend.services.errors import Conflict, NotFound
from backend.services.lineup import parse_formation

SQUAD_RULES = {"Goalkeeper": 2, "Defender": 5, "Midfielder": 5, "Attacker": 4}
SQUAD_SIZE = sum(SQUAD_RULES.values())
MAX_PER_CLUB = 3
START_BUDGET = 100.0
SORTS = {"price_desc": "p.price DESC, p.overall DESC", "price_asc": "p.price ASC, p.overall DESC",
         "rating_desc": "p.overall DESC, p.price ASC", "value": "(p.overall * 1.0 / p.price) DESC"}

PLAYER_COLUMNS = ("p.id, p.name, p.age, p.nationality, p.role, p.source_position, p.rating, p.stamina, "
                  "p.aggression, p.injury_prone, p.conduct, p.shirt_number, p.overall, p.price, "
                  "p.positions, p.ath_score, p.tech_score, p.def_score, p.attrs, "
                  "t.name AS club, t.id AS club_id")


def player_dict(r: sqlite3.Row) -> Dict[str, Any]:
    d = {k: r[k] for k in r.keys()}
    if isinstance(d.get("attrs"), str):
        d["attrs"] = json.loads(d["attrs"])
    return d


def search_players(conn, q="", role="", max_price=None, club="", sort="rating_desc", offset=0, limit=40):
    sql = f"SELECT {PLAYER_COLUMNS} FROM players p JOIN teams t ON t.id = p.team_id WHERE 1=1"
    args: List[Any] = []
    if q:
        sql += " AND p.name LIKE ?"
        args.append(f"%{q}%")
    if role:
        if role not in SQUAD_RULES:
            raise ValueError(f"Unknown role: {role}")
        sql += " AND p.role = ?"
        args.append(role)
    if max_price is not None:
        sql += " AND p.price <= ?"
        args.append(float(max_price))
    if club:
        sql += " AND t.name LIKE ?"
        args.append(f"%{club}%")
    sql += f" ORDER BY {SORTS.get(sort, SORTS['rating_desc'])}, p.id LIMIT ? OFFSET ?"
    args += [max(1, min(int(limit), 100)), max(0, int(offset))]
    return [player_dict(r) for r in conn.execute(sql, args)]


def squad_rows(conn, user_id: int) -> List[Dict[str, Any]]:
    """The manager's players on the pool's values (v6-C8c, backend/pool.py): `overall`, `rating` (= overall / 10,
    what the engine reads), `price` and `age` are the players table's, which the season end changes for the whole
    pool, and `base_overall` is the original dataset's. The per-squad growth and aged columns (v6-C7d to v6-C8b) stay
    in the database as history and are no longer added, so a change is never counted twice."""
    rows = []
    for r in conn.execute(
            f"SELECT {PLAYER_COLUMNS}, p.base_overall, s.bought_price "
            "FROM squad_players s JOIN players p ON p.id = s.player_id JOIN teams t ON t.id = p.team_id "
            "WHERE s.user_id = ? ORDER BY p.role, p.overall DESC", (user_id,)):
        d = player_dict(r)
        if d.get("base_overall") is None:
            d["base_overall"] = d["overall"]
        rows.append(d)
    return rows


def season_start(conn, user_id: int) -> Optional[int]:
    """The pool season the manager's current or last season started in (when he joined that league), or None before
    his first league (v6-C8c). The change this season is measured from the pool's values in it."""
    row = conn.execute("SELECT m.pool_season FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
                       "WHERE m.user_id = ? AND l.kind = 'league' ORDER BY m.id DESC LIMIT 1", (user_id,)).fetchone()
    return row[0] if row else None


def in_league(conn, user_id: int) -> bool:
    """True while the manager is in an open or running league (the squad is locked then;
    between seasons it unlocks so the squad can be changed). v6-C7d: only leagues lock it; the old championships
    (removed) no longer do."""
    return conn.execute("SELECT 1 FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
                        "WHERE m.user_id = ? AND l.status != 'finished' AND l.kind = 'league'",
                        (user_id,)).fetchone() is not None


def team_made(conn, user_id: int) -> bool:
    """v6-C7d: the team is made once the squad is complete and a lineup has been saved (home routing, Simulate)."""
    complete = conn.execute("SELECT COUNT(*) FROM squad_players WHERE user_id = ?", (user_id,)).fetchone()[0] == SQUAD_SIZE
    return complete and conn.execute("SELECT 1 FROM lineups WHERE user_id = ?", (user_id,)).fetchone() is not None


TEAM_NOT_MADE = "Build your team first: a complete squad and a saved lineup"


def get_squad(conn, user_id: int) -> Dict[str, Any]:
    players = squad_rows(conn, user_id)
    budget = conn.execute("SELECT budget FROM users WHERE id = ?", (user_id,)).fetchone()["budget"]
    counts = {role: sum(1 for p in players if p["role"] == role) for role in SQUAD_RULES}
    strength = squad_strength(players)
    start = season_start(conn, user_id)
    then = pool.values_at(conn, start, (p["id"] for p in players))
    rating = season_rating(conn, user_id, strength, players, then)
    best = best_xi(players)                    # v6-C8b: who makes up the rating
    # v6-C8c: each player's change this season, from the pool's values when the manager's season started: his overall
    # (the squad page's coloured figure) and his age ("21 (+1)" once the season has ended, 0 while it runs).
    for p in players:
        overall, age = then.get(p["id"], (p["overall"], p["age"]))
        p["in_best_xi"] = p["id"] in best
        p["season_change"] = round(p["overall"] - overall, 1)
        p["age_change"] = p["age"] - age
    return {
        "players": players, "budget_left": round(budget, 1), "counts": counts,
        "rules": {"roles": SQUAD_RULES, "size": SQUAD_SIZE, "max_per_club": MAX_PER_CLUB, "budget": START_BUDGET},
        "complete": len(players) == SQUAD_SIZE, "locked": in_league(conn, user_id),
        "strength": strength, "rating": rating, "best_xi": best,
    }


def squad_strength(players: List[Dict[str, Any]]) -> float:
    """Mean overall of the best XI (best goalkeeper + best 10 outfield players)."""
    gks = sorted((p["overall"] for p in players if p["role"] == "Goalkeeper"), reverse=True)[:1]
    out = sorted((p["overall"] for p in players if p["role"] != "Goalkeeper"), reverse=True)[:10]
    best = gks + out
    return round(sum(best) / len(best), 1) if best else 0.0


def best_xi(players: List[Dict[str, Any]]) -> List[int]:
    """The players squad_strength() averages (v6-C8b, for the marker on My Team): the best goalkeeper and the 10 best
    outfield players by overall. Equal overalls go to the lower player id, which never changes the average."""
    gks = sorted((p for p in players if p["role"] == "Goalkeeper"), key=lambda p: (-p["overall"], p["id"]))[:1]
    out = sorted((p for p in players if p["role"] != "Goalkeeper"), key=lambda p: (-p["overall"], p["id"]))[:10]
    return [p["id"] for p in gks + out]


def season_rating(conn, user_id: int, value: float, players: Optional[List[Dict[str, Any]]] = None,
                  then: Optional[Dict[int, tuple]] = None) -> Dict[str, Any]:
    """The team rating and its change since the season start (v6-C8b).

    season None: no league yet, so no season start. season "current": the manager is in a league that is open or
    running; his squad has been locked since he joined it, so the season started with the same players on the pool's
    values of the pool season he joined in (v6-C8c: with one manager that is today's rating, change 0; when another
    league ends the pool season first, his players change during his season and the change shows it).
    season "last": between seasons, the rating the last season started with, stored when that season was recorded
    (season_records.rating_at_season_start; None for seasons recorded before v6-C8b)."""
    latest = conn.execute("SELECT l.id, l.status FROM league_members m JOIN fantasy_leagues l ON l.id = m.league_id "
                          "WHERE m.user_id = ? AND l.kind = 'league' ORDER BY m.id DESC LIMIT 1", (user_id,)).fetchone()
    if latest is None:
        season, start = None, None
    elif latest["status"] != "finished":
        if players is None:
            players = squad_rows(conn, user_id)
        if then is None:
            then = pool.values_at(conn, season_start(conn, user_id), (p["id"] for p in players))
        season = "current"
        start = squad_strength([{**p, "overall": then.get(p["id"], (p["overall"],))[0]} for p in players])
    else:
        row = conn.execute("SELECT rating_at_season_start FROM season_records WHERE user_id = ? AND league_id = ?",
                           (user_id, latest["id"])).fetchone()
        season, start = "last", (row[0] if row else None)
    return {"value": value, "season": season, "season_start": start,
            "change": round(value - start, 1) if start is not None else None}


def can_sign(conn, user_id: int, player_id: int) -> Dict[str, Any]:
    """The checks of buy() as data (chunk 6B), shared with the recruitment player card so that the card and
    the buy endpoint give identical messages. The rules and their order are unchanged. Returns
    {"ok", "code" (None | locked | not_found | owned | role_full | club_limit | budget | reserve), "reason", "player"}."""
    def no(code, reason, player=None):
        return {"ok": False, "code": code, "reason": reason, "player": player}
    if in_league(conn, user_id):
        return no("locked", "Your squad is locked while you are in a league")
    p = conn.execute(f"SELECT {PLAYER_COLUMNS} FROM players p JOIN teams t ON t.id = p.team_id WHERE p.id = ?",
                     (player_id,)).fetchone()
    if p is None:
        return no("not_found", "Player not found")
    squad = squad_rows(conn, user_id)
    if any(s["id"] == player_id for s in squad):
        return no("owned", f"{p['name']} is already in your squad", p)
    if sum(1 for s in squad if s["role"] == p["role"]) >= SQUAD_RULES[p["role"]]:
        return no("role_full", f"You already have {SQUAD_RULES[p['role']]} {p['role'].lower()}s", p)
    if sum(1 for s in squad if s["club_id"] == p["club_id"]) >= MAX_PER_CLUB:
        return no("club_limit", f"You already have {MAX_PER_CLUB} players from {p['club']}", p)
    budget = conn.execute("SELECT budget FROM users WHERE id = ?", (user_id,)).fetchone()["budget"]
    if p["price"] > budget + 1e-9:
        return no("budget", f"{p['name']} costs {p['price']:.1f}M and you have {budget:.1f}M left", p)
    # Never let a purchase make the squad impossible to finish: keep enough money for the
    # cheapest player in every place still empty after this one.
    slots_after = SQUAD_SIZE - len(squad) - 1
    floor = conn.execute("SELECT MIN(price) FROM players").fetchone()[0]
    if budget - p["price"] < slots_after * floor - 1e-9:
        return no("reserve", f"Buying {p['name']} would leave {budget - p['price']:.1f}M for {slots_after} more players "
                             f"(at least {slots_after * floor:.1f}M needed)", p)
    return {"ok": True, "code": None, "reason": None, "player": p}


def buy(conn, user_id: int, player_id: int) -> Dict[str, Any]:
    # chunk 6B: the checks and the write run in one IMMEDIATE transaction, so two requests (a double click on
    # Sign, two tabs) are serialised: the second sees the first purchase and gets the usual 409 message.
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        check = can_sign(conn, user_id, player_id)
        if not check["ok"]:
            raise (NotFound if check["code"] == "not_found" else Conflict)(check["reason"])
        p = check["player"]
        conn.execute("INSERT INTO squad_players(user_id, player_id, bought_price) VALUES (?, ?, ?)",
                     (user_id, player_id, p["price"]))
        conn.execute("UPDATE users SET budget = ROUND(budget - ?, 1) WHERE id = ?", (p["price"], user_id))
        conn.execute("DELETE FROM lineups WHERE user_id = ?", (user_id,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return get_squad(conn, user_id)


def sell(conn, user_id: int, player_id: int) -> Dict[str, Any]:
    if in_league(conn, user_id):
        raise Conflict("Your squad is locked while you are in a league")
    row = conn.execute("SELECT bought_price FROM squad_players WHERE user_id = ? AND player_id = ?",
                       (user_id, player_id)).fetchone()
    if row is None:
        raise NotFound("That player is not in your squad")
    conn.execute("DELETE FROM squad_players WHERE user_id = ? AND player_id = ?", (user_id, player_id))
    conn.execute("UPDATE users SET budget = ROUND(budget + ?, 1) WHERE id = ?", (row["bought_price"], user_id))
    conn.execute("DELETE FROM lineups WHERE user_id = ?", (user_id,))
    conn.commit()
    return get_squad(conn, user_id)


# ---------------------------------------------------------------- lineups
def auto_lineup(players: List[Dict[str, Any]], formation_text: str) -> List[int]:
    """Best goalkeeper + best N per line for the formation (ids)."""
    d, m, a = parse_formation(formation_text)
    pick = []
    for role, n in (("Goalkeeper", 1), ("Defender", d), ("Midfielder", m), ("Attacker", a)):
        pick += [p["id"] for p in sorted((p for p in players if p["role"] == role), key=lambda p: -p["overall"])[:n]]
    return pick


def validate_lineup(players: List[Dict[str, Any]], formation_text: str, starter_ids: List[int]) -> None:
    if formation_text not in config.FORMATIONS:
        raise ValueError(f"Unsupported formation: {formation_text}")
    d, m, a = parse_formation(formation_text)
    by_id = {p["id"]: p for p in players}
    ids = [int(i) for i in starter_ids]
    if len(ids) != 11 or len(set(ids)) != 11:
        raise ValueError("Pick exactly 11 different players")
    if any(i not in by_id for i in ids):
        raise ValueError("Every starter must be in your squad")
    roles = [by_id[i]["role"] for i in ids]
    want = {"Goalkeeper": 1, "Defender": d, "Midfielder": m, "Attacker": a}
    for role, n in want.items():
        if roles.count(role) != n:
            raise ValueError(f"A {formation_text} needs {n} {role.lower()}{'s' if n != 1 else ''}, you picked {roles.count(role)}")


# starter_ids storage (v6-C2, Part B). A lineup saved from the pitch keeps the coach's slot order and is stored as
# {"slots": [11 ids, slot by slot]}; a plain JSON list (every lineup saved before v6-C2, and saves without a slot
# order) has no slot meaning and keeps the automatic placement. Same column, no migration, schema stays 8.
def encode_starters(ids: List[int], slot_order: bool = False) -> str:
    ids = [int(i) for i in ids]
    return json.dumps({"slots": ids}) if slot_order else json.dumps(ids)


def decode_starters(text: str):
    """(ids, slot_order) from the stored starter_ids."""
    value = json.loads(text)
    if isinstance(value, dict):
        return [int(i) for i in value["slots"]], True
    return [int(i) for i in value], False


def validate_slot_order(players: List[Dict[str, Any]], formation_text: str, starter_ids: List[int]) -> None:
    """Part B: starter_ids in slot order - each player must belong to his slot's line (validate_lineup, unchanged,
    checks the counts). A midfielder in a defender's spot is refused."""
    from backend import formation as F
    by_id = {p["id"]: p for p in players}
    F.assign_in_order(formation_text, [by_id[int(i)] for i in starter_ids])


def get_lineup(conn, user_id: int) -> Dict[str, Any]:
    from backend.tactics import Tactics
    players = squad_rows(conn, user_id)
    row = conn.execute("SELECT formation, starter_ids, tactics FROM lineups WHERE user_id = ?", (user_id,)).fetchone()
    if row is not None:
        (starters, slot_order), formation, saved = decode_starters(row["starter_ids"]), row["formation"], True
        tactics = Tactics.from_dict(json.loads(row["tactics"]) if row["tactics"] else {})
    else:
        formation, saved, tactics, slot_order = config.DEFAULT_FORMATION, False, Tactics(), False
        starters = auto_lineup(players, formation) if len(players) == SQUAD_SIZE else []
    return {"formation": formation, "starter_ids": starters, "slot_order": slot_order, "saved": saved,
            "players": players, "formations": config.FORMATIONS,
            "tactics": tactics.for_formation(formation).to_dict()}


def save_lineup(conn, user_id: int, formation_text: str, starter_ids: Optional[List[int]],
                tactics: Optional[Dict[str, Any]] = None, slot_order: bool = False) -> Dict[str, Any]:
    """`slot_order=True`: starter_ids are in slot order (the pitch, Part B) and are stored that way."""
    from backend.tactics import Tactics
    players = squad_rows(conn, user_id)
    if len(players) != SQUAD_SIZE:
        raise Conflict("Complete your 16-player squad first")
    slot_order = slot_order is True
    if not starter_ids:
        starter_ids, slot_order = auto_lineup(players, formation_text), False
    validate_lineup(players, formation_text, starter_ids)
    if slot_order:
        validate_slot_order(players, formation_text, starter_ids)
    if tactics is None:          # keep the saved tactics when only the XI changes
        row = conn.execute("SELECT tactics FROM lineups WHERE user_id = ?", (user_id,)).fetchone()
        tactics = json.loads(row["tactics"]) if row and row["tactics"] else {}
    t = Tactics.from_dict(tactics).for_formation(formation_text)
    conn.execute("INSERT OR REPLACE INTO lineups(user_id, formation, starter_ids, tactics) VALUES (?, ?, ?, ?)",
                 (user_id, formation_text, encode_starters(starter_ids, slot_order), json.dumps(t.to_dict())))
    conn.commit()
    return get_lineup(conn, user_id)
