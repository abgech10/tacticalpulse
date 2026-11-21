"""
Endpoints the recruitment service calls on the web app (v6-C8). Not for browsers: every request must carry a valid
signature (shared/signing.py, keyed with TFA_INTERNAL_SECRET from the environment), or the answer is 401.

    GET  /internal/squad[?fit=<player_id>]     as a manager: budget, squad size, the squad's player ids and, with
                                               `fit`, the squad-fit check (squad_service.can_sign) for that player
    POST /internal/squad/buy                   as a manager: squad_service.buy() with every squad rule; the answer
                                               (status and message) is exactly that of /api/squad/buy
    GET  /internal/catalogue[?fingerprint=X]   as the service: the players and clubs Recruitment shows
    GET  /internal/recruitment/export          as the service: the recruitment rows kept in football.db by builds up
                                               to v6-C7d, page by page, for the recruitment service's one-time copy

The recruitment service never opens football.db; this is the only way it sees the web app's data.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict

from flask import Blueprint, current_app, g, jsonify, request

from backend.api_user import body, conn
from backend.services import squad_service
from backend.services.errors import Forbidden, NotFound
from shared import signing

log = logging.getLogger("tfa.internal")

internal_api = Blueprint("internal_api", __name__, url_prefix="/internal")

CATALOGUE_PLAYERS = ("id", "team_id", "name", "age", "role", "price", "overall", "sofifa_id", "positions")
CATALOGUE_TEAMS = ("id", "name")
EXPORT_TABLES = ("recruitment_versions", "recruitment_scores", "recruitment_syncs", "recruitment_shortlist")
EXPORT_MAX = 20000


@internal_api.before_request
def signed_requests_only():
    user = signing.verify(current_app.extensions.get("internal_secret"), request.headers, request.method,
                          signing.target(request.path, request.query_string), request.get_data(cache=True))
    if user is None:
        log.warning("Refused %s %s: the signature is missing or wrong", request.method, request.path)
        return jsonify({"error": "Missing or wrong signature"}), 401
    g.signed_user = user


def manager() -> int:
    if g.signed_user == signing.SERVICE_USER:
        raise Forbidden("This call is made for a manager")
    user_id = int(g.signed_user)
    if conn().execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise NotFound("Unknown manager")
    return user_id


def service_only() -> None:
    if g.signed_user != signing.SERVICE_USER:
        raise Forbidden("This call is made by the recruitment service")


# ---------------------------------------------------------------- the squad (for the squad-fit check) and signing
@internal_api.get("/squad")
def squad():
    user_id = manager()
    c = conn()
    budget = c.execute("SELECT budget FROM users WHERE id = ?", (user_id,)).fetchone()["budget"]
    ids = [r[0] for r in c.execute("SELECT player_id FROM squad_players WHERE user_id = ? ORDER BY player_id",
                                   (user_id,))]
    out: Dict[str, Any] = {"budget_left": round(budget, 1), "squad_size": len(ids),
                           "squad_complete": len(ids) >= squad_service.SQUAD_SIZE, "player_ids": ids}
    fit = request.args.get("fit")
    if fit is not None:
        if not fit.isdigit():
            raise ValueError("fit must be a player id")
        check = squad_service.can_sign(c, user_id, int(fit))
        out["fit"] = {"ok": check["ok"], "code": check["code"], "reason": check["reason"]}
    return jsonify(out)


@internal_api.post("/squad/buy")
def buy():
    # the same call as /api/squad/buy (backend/api_user.py), for the manager named in the signed header
    return jsonify(squad_service.buy(conn(), manager(), int(body().get("player_id", 0))))


# ---------------------------------------------------------------- the player catalogue
def catalogue(c) -> Dict[str, Any]:
    """The players and clubs Recruitment shows, with a fingerprint of their content. The web app's players change only
    at a pool season end (v6-C8c: ages, overalls and prices), so this is built once per pool season and reused; a new
    fingerprint tells the recruitment service to copy the catalogue again (its scores are not touched)."""
    from backend import pool
    season = pool.current(c)
    cached = current_app.extensions.get("catalogue")
    if cached is not None and cached.get("_pool_season") == season:
        return {k: v for k, v in cached.items() if k != "_pool_season"}
    players = [list(r) for r in c.execute(f"SELECT {', '.join(CATALOGUE_PLAYERS)} FROM players ORDER BY id")]
    teams = [list(r) for r in c.execute(f"SELECT {', '.join(CATALOGUE_TEAMS)} FROM teams ORDER BY id")]
    payload = {"columns": {"players": list(CATALOGUE_PLAYERS), "teams": list(CATALOGUE_TEAMS)},
               "players": players, "teams": teams}
    payload["fingerprint"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:32]
    current_app.extensions["catalogue"] = {**payload, "_pool_season": season}
    return payload


@internal_api.get("/catalogue")
def catalogue_view():
    service_only()
    data = catalogue(conn())
    if request.args.get("fingerprint") == data["fingerprint"]:
        return jsonify({"fingerprint": data["fingerprint"], "unchanged": True})
    return jsonify(data)


# ---------------------------------------------------------------- the one-time copy of football.db's recruitment rows
@internal_api.get("/recruitment/export")
def recruitment_export():
    """Rows of one recruitment table of football.db, in rowid order, `limit` at a time after rowid `after`.
    Read only: the web app no longer writes these tables (meta 'recruitment_tables' says where they went)."""
    service_only()
    table = request.args.get("table", "")
    if table not in EXPORT_TABLES:
        raise ValueError("Unknown table")
    after = request.args.get("after", "0")
    limit = request.args.get("limit", "5000")
    if not after.isdigit() or not limit.isdigit() or not 1 <= int(limit) <= EXPORT_MAX:
        raise ValueError("after and limit must be whole numbers (limit 1 to 20000)")
    c = conn()
    if c.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is None:
        return jsonify({"table": table, "missing": True, "columns": [], "rows": [], "next": None, "total": 0})
    columns = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
    rows = c.execute(f"SELECT rowid AS _rowid_, {', '.join(columns)} FROM {table} WHERE rowid > ? ORDER BY rowid "
                     f"LIMIT ?", (int(after), int(limit))).fetchall()
    total = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return jsonify({"table": table, "missing": False, "columns": columns,
                    "rows": [[r[col] for col in columns] for r in rows],
                    "next": rows[-1]["_rowid_"] if len(rows) == int(limit) else None, "total": total})
