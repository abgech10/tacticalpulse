"""
Messages page (v6-C7): the manager's notifications in three groups. The group comes from the message's existing
`kind`, so no new column is needed:

    result, friendly -> Matches        live -> Live (pauses waiting for a decision)        anything else -> League news
    (season, league, division moves, the welcome message and old championship messages are league news)

v6-C7d: each message also carries `href`, the page its link opens today. A league result keeps its stored link
"simulation.html?fixture=N" (the form every result message has had); the Simulation page is gone and the report is
match.html, so the pages follow `href`. Messages about the removed championships keep their text and open nothing.

v6-C8b: the Live group shows one entry per match, its latest pause, and nothing for a match that is over. Older
pauses and a finished match's pauses stay in the database, hidden (live_visible below); a finished match's pauses are
also marked read (live_service._finish, league_service.store_result). The Live unread count, and the unread total on
the navbar, count only the visible pauses that still wait for a decision (unread).
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional

from backend.services.errors import NotFound

GROUPS = ("matches", "live", "news")
GROUP_LABEL = {"matches": "Matches", "live": "Live", "news": "League news"}
KIND_GROUP = {"result": "matches", "friendly": "matches", "live": "live"}
GROUP_SQL = "CASE kind WHEN 'result' THEN 'matches' WHEN 'friendly' THEN 'matches' WHEN 'live' THEN 'live' ELSE 'news' END"
LIMIT = 100


def group_of(kind: str) -> str:
    return KIND_GROUP.get(kind, "news")


def page_for(link: Optional[str]) -> Optional[str]:
    """The page a stored message link opens (v6-C7d): a league match report is match.html; a removed page opens
    nothing (None); anything else is the link itself."""
    if not link:
        return None
    if link.startswith("simulation.html?fixture="):
        return "match.html?" + link.split("?", 1)[1]
    if link.startswith(("championships.html", "simulation.html")):
        return None
    return link


def _check(group: Optional[str]) -> Optional[str]:
    if group in (None, "", "all"):
        return None
    if group not in GROUPS:
        raise ValueError("group must be matches, live or news")
    return group


def fixture_of(link: Optional[str]) -> Optional[int]:
    """The fixture of a live pause link, "live.html?fixture=12&minute=60" -> 12 (None when there is none)."""
    try:
        return int(str(link).split("fixture=", 1)[1].split("&", 1)[0])
    except (IndexError, ValueError):
        return None


def live_visible(conn: sqlite3.Connection, user_id: int) -> Dict[int, bool]:
    """The Live messages shown, {id: is_read} (v6-C8b): for each match, its latest pause only, and none for a match
    that is over (the manager's live match finished or was abandoned, or the manager's fixture has been played)."""
    latest: Dict[Any, sqlite3.Row] = {}
    for r in conn.execute("SELECT id, link, is_read FROM notifications WHERE user_id = ? AND kind = 'live' ORDER BY id",
                          (user_id,)):
        fixture = fixture_of(r["link"])
        latest[fixture if fixture is not None else ("message", r["id"])] = r      # a later pause replaces the earlier
    fixtures = sorted(k for k in latest if isinstance(k, int))
    over: set = set()
    if fixtures:
        marks = ", ".join("?" * len(fixtures))
        over = {r[0] for r in conn.execute(
            f"SELECT fixture_id FROM live_matches WHERE user_id = ? AND status != 'running' AND fixture_id IN ({marks}) "
            f"UNION SELECT f.id FROM fixtures f JOIN league_members m ON m.id IN (f.home_member_id, f.away_member_id) "
            f"WHERE m.user_id = ? AND f.status = 'played' AND f.id IN ({marks})",
            (user_id, *fixtures, user_id, *fixtures))}
    return {r["id"]: bool(r["is_read"]) for key, r in latest.items() if key not in over}


def counts(conn: sqlite3.Connection, user_id: int) -> List[Dict[str, Any]]:
    rows = {r["grp"]: r for r in conn.execute(
        f"SELECT {GROUP_SQL} AS grp, COUNT(*) AS total, SUM(is_read = 0) AS unread FROM notifications "
        "WHERE user_id = ? AND kind != 'live' GROUP BY grp", (user_id,))}
    live = live_visible(conn, user_id)
    totals = {g: (rows[g]["total"], rows[g]["unread"]) if g in rows else (0, 0) for g in GROUPS}
    totals["live"] = (len(live), sum(1 for read in live.values() if not read))
    return [{"id": g, "label": GROUP_LABEL[g], "total": totals[g][0], "unread": totals[g][1]} for g in GROUPS]


def unread_total(conn: sqlite3.Connection, user_id: int) -> int:
    """The navbar's count: the unread messages the Messages page shows (v6-C8b: hidden pauses do not count)."""
    return sum(g["unread"] for g in counts(conn, user_id))


def listing(conn: sqlite3.Connection, user_id: int, group: Optional[str] = None, limit: int = LIMIT) -> Dict[str, Any]:
    group = _check(group)
    live = sorted(live_visible(conn, user_id))
    shown_live = f"id IN ({', '.join('?' * len(live))})" if live else "0"
    sql = (f"SELECT id, kind, text, link, is_read, created_at FROM notifications WHERE user_id = ? "
           f"AND (kind != 'live' OR {shown_live})")
    args: list = [user_id, *live]
    if group:
        sql += f" AND {GROUP_SQL} = ?"
        args.append(group)
    rows = conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, max(1, min(int(limit), LIMIT)))).fetchall()
    return {"group": group, "groups": counts(conn, user_id),
            "messages": [{**dict(r), "is_read": bool(r["is_read"]), "group": group_of(r["kind"]), "href": page_for(r["link"])}
                         for r in rows]}


def mark_read(conn: sqlite3.Connection, user_id: int, message_id: int) -> Dict[str, Any]:
    cur = conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?", (message_id, user_id))
    if cur.rowcount != 1:
        conn.rollback()
        raise NotFound("Message not found")
    conn.commit()
    return {"ok": True, "groups": counts(conn, user_id)}


def mark_group_read(conn: sqlite3.Connection, user_id: int, group: Optional[str] = None) -> Dict[str, Any]:
    group = _check(group)
    if group:
        conn.execute(f"UPDATE notifications SET is_read = 1 WHERE user_id = ? AND {GROUP_SQL} = ?", (user_id, group))
    else:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user_id,))
    conn.commit()
    return {"ok": True, "groups": counts(conn, user_id)}
