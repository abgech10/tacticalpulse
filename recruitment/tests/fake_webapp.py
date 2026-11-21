"""
A stand-in for the web app, for the recruitment service's own tests (v6-C8). It answers the four signed calls the
service makes (shared/signing.py), from a small made-up catalogue, so these tests run with nothing but recruitment/
and shared/ on the path: no web app code, no football.db.
"""
from __future__ import annotations

import hashlib
import json
import urllib.parse
from typing import Dict, List, Optional

from flask import Flask, g, jsonify, request

from shared import signing

ROLES = ("Goalkeeper", "Defender", "Midfielder", "Attacker")
SQUAD_SIZE = 16
PLAYER_COLUMNS = ["id", "team_id", "name", "age", "role", "price", "overall", "sofifa_id", "positions"]


def catalogue(n_players: int = 40, n_teams: int = 4):
    teams = [[t, f"Club {t}"] for t in range(1, n_teams + 1)]
    players = []
    for i in range(1, n_players + 1):
        role = ROLES[i % 4]
        players.append([i, (i % n_teams) + 1, f"Player {i:02d}", 18 + i % 15, role, round(4.0 + (i % 9) * 0.5, 1),
                        60 + i % 25, 100000 + i, {"Goalkeeper": "GK", "Defender": "CB", "Midfielder": "CM",
                                                  "Attacker": "ST"}[role]])
    return players, teams


def score_rows(players, version="FAKE-1", scored_at="2026-01-01T00:00:00", skip=()):
    """Rows of the scores table (the 13 columns) for the made-up players; `skip`: player ids left out."""
    rows = []
    for p in players:
        if p[0] in skip:
            continue
        market = 1_000_000.0 * (1 + p[0] % 7)
        model = market * (1.4 if p[0] % 2 else 0.8)
        rows.append({"sofifa_id": p[7], "short_name": p[2], "age": p[3], "position_group": "MID",
                     "market_value_eur": market, "model_value_eur": model,
                     "value_gap_pct": round((model - market) / market * 100, 4), "cluster_id": p[0] % 3,
                     "cluster_name": f"Cluster {p[0] % 3}", "is_anomaly": 0, "is_goalkeeper": int(p[4] == "Goalkeeper"),
                     "model_version": version, "scored_at": scored_at})
    return rows


class FakeWebApp:
    def __init__(self, secret: bytes, players=None, teams=None, export: Optional[Dict[str, Dict]] = None):
        self.secret = secret
        self.players, self.teams = (players, teams) if players is not None else catalogue()
        self.export = export or {}
        self.budget: Dict[int, float] = {}
        self.squads: Dict[int, List[int]] = {}
        self.calls: List[tuple] = []
        app = self.app = Flask("fake_webapp")

        @app.before_request
        def signed_only():
            user = signing.verify(self.secret, request.headers, request.method,
                                  signing.target(request.path, request.query_string), request.get_data(cache=True))
            self.calls.append((request.method, request.path, user))
            if user is None:
                return jsonify({"error": "Missing or wrong signature"}), 401
            g.user = user

        @app.get("/internal/squad")
        def squad():
            uid = int(g.user)
            ids = self.squads.setdefault(uid, [])
            out = {"budget_left": round(self.budget.setdefault(uid, 100.0), 1), "squad_size": len(ids),
                   "squad_complete": len(ids) >= SQUAD_SIZE, "player_ids": sorted(ids)}
            if request.args.get("fit"):
                out["fit"] = self.fit(uid, int(request.args["fit"]))
            return jsonify(out)

        @app.post("/internal/squad/buy")
        def buy():
            uid, pid = int(g.user), int((request.get_json(silent=True) or {}).get("player_id", 0))
            check = self.fit(uid, pid)
            if not check["ok"]:
                return jsonify({"error": check["reason"]}), 404 if check["code"] == "not_found" else 409
            price = next(p[5] for p in self.players if p[0] == pid)
            self.squads.setdefault(uid, []).append(pid)
            self.budget[uid] = round(self.budget.setdefault(uid, 100.0) - price, 1)
            return jsonify({"players": [{"id": i} for i in self.squads[uid]], "budget_left": self.budget[uid]})

        @app.get("/internal/catalogue")
        def catalogue_view():
            if g.user != signing.SERVICE_USER:
                return jsonify({"error": "This call is made by the recruitment service"}), 403
            data = self.catalogue_payload()
            if request.args.get("fingerprint") == data["fingerprint"]:
                return jsonify({"fingerprint": data["fingerprint"], "unchanged": True})
            return jsonify(data)

        @app.get("/internal/recruitment/export")
        def export_view():
            if g.user != signing.SERVICE_USER:
                return jsonify({"error": "This call is made by the recruitment service"}), 403
            table = request.args["table"]
            after, limit = int(request.args.get("after", 0)), int(request.args.get("limit", 5000))
            if table not in self.export:
                return jsonify({"table": table, "missing": True, "columns": [], "rows": [], "next": None, "total": 0})
            columns, rows = self.export[table]["columns"], self.export[table]["rows"]     # rows: (rowid, values)
            part = [r for r in rows if r[0] > after][:limit]
            return jsonify({"table": table, "missing": False, "columns": columns, "rows": [list(v) for _i, v in part],
                            "next": part[-1][0] if len(part) == limit else None, "total": len(rows)})

    def fit(self, uid: int, pid: int) -> Dict:
        p = next((p for p in self.players if p[0] == pid), None)
        if p is None:
            return {"ok": False, "code": "not_found", "reason": "Player not found"}
        if pid in self.squads.setdefault(uid, []):
            return {"ok": False, "code": "owned", "reason": f"{p[2]} is already in your squad"}
        budget = self.budget.setdefault(uid, 100.0)
        if p[5] > budget + 1e-9:
            return {"ok": False, "code": "budget", "reason": f"{p[2]} costs {p[5]:.1f}M and you have {budget:.1f}M left"}
        return {"ok": True, "code": None, "reason": None}

    def catalogue_payload(self):
        payload = {"columns": {"players": PLAYER_COLUMNS, "teams": ["id", "name"]}, "players": self.players,
                   "teams": self.teams}
        payload["fingerprint"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]
        return payload


class Transport:
    """(method, url, headers, body, timeout) -> (status, headers, body) through a Flask app's test client."""

    def __init__(self, app=None):
        self.app, self.down = app, False

    def __call__(self, method, url, headers, body, timeout):
        if self.down or self.app is None:
            raise ConnectionRefusedError(111, "Connection refused (test: the web app is stopped)")
        parts = urllib.parse.urlsplit(url)
        resp = self.app.test_client().open(urllib.parse.unquote(parts.path), method=method, query_string=parts.query,
                                           headers=headers, data=body or None)
        return resp.status_code, dict(resp.headers.items()), resp.get_data()
