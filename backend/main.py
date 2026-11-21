"""
Flask application: serves the website and the JSON API.

    python run.py                # from the project root

v6-C8: Recruitment runs as its own service (the recruitment/ package, port 5001). This app forwards /api/recruitment/*
to it (backend/gateway.py) and answers its signed calls (backend/api_internal.py); it keeps everything else.
"""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

from flask import Flask, g, jsonify, redirect, request, send_from_directory, session
from werkzeug.exceptions import HTTPException

from backend import config
from backend.db.database import connect, is_seeded, migrate
from backend.db.seed_from_csv import seed_database
from backend.api_user import REMEMBER_FOR, bp as user_api
from backend.services.errors import Conflict, Forbidden, NotFound, TooManyRequests, Unauthorized
from backend.services.match_service import MatchService

log = logging.getLogger("tfa")
_FROM_ENV = object()
RECRUITMENT_MOVED = ("moved to the recruitment service in v6-C8 (its own recruitment.db, copied once over HTTP); "
                     "the tables are kept here and no longer written")


def prepare_database(db_path, csv_path=None, auto_seed: bool = True) -> None:
    """Build the database on the first start and upgrade it in place (server and command-line tools)."""
    csv_path = csv_path or config.PLAYERS_CSV
    if auto_seed and not is_seeded(db_path):
        log.info("Building the database from %s (a few seconds)...", csv_path)
        log.info("Database ready: %s", seed_database(csv_path, db_path))
    for step in migrate(db_path, csv_path):
        log.info("Database upgraded (%s); accounts and leagues kept", step)
    conn = connect(db_path)
    try:
        from backend.db.database import ensure_role_attributes
        filled = ensure_role_attributes(conn, csv_path)     # v6-C2: attributes for the tactical roles (data only)
        if filled is not None:
            log.info("Player attributes extended for the tactical roles (%d players matched in the CSV); "
                     "accounts and leagues kept", filled)
        from backend.services.league_service import LeagueService
        LeagueService(conn).backfill_season_records()      # honours for seasons finished before this version
        # v6-C8: the recruitment tables stay (schema 10 unchanged) but belong to the recruitment service now
        has_meta = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone()
        if has_meta and conn.execute("SELECT 1 FROM meta WHERE key = 'recruitment_tables'").fetchone() is None:
            conn.execute("INSERT INTO meta(key, value) VALUES ('recruitment_tables', ?)", (RECRUITMENT_MOVED,))
            conn.commit()
            log.info("Recruitment tables marked as moved to the recruitment service (kept, no longer written)")
    finally:
        conn.close()


def create_app(db_path=None, csv_path=None, auto_seed: bool = True, recruitment_transport=None,
               internal_secret=_FROM_ENV, recruitment_url=None) -> Flask:
    """v6-C8: `recruitment_url` (default TFA_RECRUITMENT_URL) is where the recruitment service answers;
    `recruitment_transport` replaces HTTP to it (tests: the service in the same process); `internal_secret` is for
    tests only, the app reads TFA_INTERNAL_SECRET from the environment."""
    db_path = db_path or config.DB_PATH
    csv_path = csv_path or config.PLAYERS_CSV

    log.info("TacticalPulse build %s", config.BUILD)
    prepare_database(db_path, csv_path, auto_seed)

    app = Flask(__name__, static_folder=str(config.FRONTEND_DIR), static_url_path="")
    app.config["DB_PATH"] = str(db_path)
    app.config.update(SECRET_KEY=secret_key(Path(db_path).parent), SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=REMEMBER_FOR)

    def get_conn():
        if "conn" not in g:
            g.conn = connect(app.config["DB_PATH"])
        return g.conn

    @app.before_request
    def provide_conn():
        g.conn_factory = get_conn

    def service() -> MatchService:
        if "svc" not in g:
            g.svc = MatchService(get_conn())
        return g.svc

    app.register_blueprint(user_api)
    # v6-C8: Recruitment is a separate service; this app forwards to it and answers its signed calls
    from backend.api_internal import internal_api
    from backend.gateway import RecruitmentClient, gateway
    from shared import signing
    secret = signing.secret_from_env() if internal_secret is _FROM_ENV else (
        internal_secret.encode("utf-8") if isinstance(internal_secret, str) else internal_secret)
    if not secret:
        log.warning("%s is not set: Recruitment shows \"temporarily unavailable\" and the recruitment service's calls "
                    "are refused. Set the same value for both services.", signing.SECRET_ENV)
    app.extensions["internal_secret"] = secret
    app.extensions["recruitment_client"] = RecruitmentClient(recruitment_url or config.RECRUITMENT_URL, secret,
                                                             recruitment_transport)
    app.register_blueprint(gateway)
    app.register_blueprint(internal_api)

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("conn", None)
        g.pop("svc", None)
        if conn is not None:
            conn.close()

    # ---- pages ----------------------------------------------------------
    def signed_in_user():
        user_id = session.get("user_id")
        if user_id and get_conn().execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is not None:
            return int(user_id)
        return None

    @app.route("/")
    @app.route("/index.html")
    def index():
        # v6-C7: a visitor who is not signed in gets the start page.
        # v6-C7d: a signed-in manager is sent to where he plays (services/play_service.home_target): no team yet ->
        # My Team; team made and a league match due -> straight to that match; team made, nothing due -> My Team.
        from backend.services.play_service import home_target
        user_id = signed_in_user()
        if user_id is None:
            page = send_from_directory(app.static_folder, "start.html")
        else:
            page = redirect(home_target(get_conn(), user_id), code=302)
        page.headers["Cache-Control"] = "no-store"          # one address, several answers: never serve a cached one
        page.headers["Vary"] = "Cookie"
        return page

    @app.route("/favicon.ico")
    def favicon():
        return send_from_directory(Path(app.static_folder) / "assets" / "images", "logo.jpg")

    # ---- API ------------------------------------------------------------
    @app.get("/api/meta")
    def meta():
        s = service()
        return jsonify({"build": config.BUILD, "formations": config.FORMATIONS, "default_formation": config.DEFAULT_FORMATION,
                        "engines": [{"id": "calibrated", "name": "Calibrated (realistic)"},
                                    {"id": "java", "name": "Original Java rules"}],
                        "referees": s.list_referees(), "leagues": s.list_leagues(),
                        "recruitment": app.extensions["recruitment_client"].service_meta()})   # v6-C8: its build

    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True, "service": "main", "build": config.BUILD})

    @app.get("/api/teams")
    def teams():
        return jsonify(service().list_teams(request.args.get("q", "").strip(),
                                            request.args.get("league", "").strip()))

    @app.get("/api/teams/<int:team_id>/lineup")
    def team_lineup(team_id: int):
        formation = request.args.get("formation", config.DEFAULT_FORMATION)
        if formation not in config.FORMATIONS:
            return jsonify({"error": f"Unsupported formation: {formation}"}), 400
        t = service().build_team(team_id, formation)
        t["formation"] = list(t["formation"])
        return jsonify(t)

    @app.get("/api/matches")
    def matches():
        return jsonify(service().recent_matches(min(int(request.args.get("limit", 10)), 50)))

    @app.get("/api/matches/<int:match_id>")
    def match(match_id: int):
        return jsonify(service().get_match(match_id))

    # ---- errors ---------------------------------------------------------
    @app.errorhandler(NotFound)
    def not_found(exc):
        return jsonify({"error": str(exc)}), 404

    @app.errorhandler(Conflict)
    def conflict(exc):
        return jsonify({"error": str(exc)}), 409

    @app.errorhandler(Unauthorized)
    def unauthorized(exc):
        return jsonify({"error": str(exc)}), 401

    @app.errorhandler(Forbidden)
    def forbidden(exc):
        return jsonify({"error": str(exc)}), 403

    @app.errorhandler(TooManyRequests)
    def too_many(exc):
        return jsonify({"error": str(exc)}), 429

    @app.errorhandler(ValueError)
    def bad_request(exc):
        return jsonify({"error": str(exc)}), 400

    NOT_FOUND_PAGE = ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"UTF-8\"><meta name=\"viewport\" "
                      "content=\"width=device-width, initial-scale=1\"><title>Not found | The Football Analysis</title>"
                      "<link rel=\"stylesheet\" href=\"/css/style.css\"><link rel=\"stylesheet\" href=\"/css/simulation.css\">"
                      "<link rel=\"stylesheet\" href=\"/css/manager.css\"></head><body>"
                      "<main id=\"main\" class=\"container sim-page\"><header class=\"sim-heading\"><h1>Not found</h1>"
                      "<p>This page does not exist (any more). <a class=\"mt-back\" href=\"/\">Go to the home page</a></p>"
                      f"</header></main><footer><p class=\"build-tag\">Build {config.BUILD}</p></footer></body></html>")

    @app.errorhandler(404)
    def http_404(_exc):
        # v6-C7d: a page asked for by the browser (a removed one such as simulation.html) gets a small "Not found" page;
        # the API and everything else keep the JSON answer.
        if request.method == "GET" and not request.path.startswith("/api/") and request.path.endswith((".html", "/")):
            return NOT_FOUND_PAGE, 404, {"Content-Type": "text/html; charset=utf-8"}
        return jsonify({"error": "Not found"}), 404

    def route_exists(path: str) -> bool:
        """True when some route (or a real file of the site) answers this path. The site's files are served from
        the root, so any path "matches" the file route for GET; only a real file counts."""
        from werkzeug.security import safe_join
        try:
            endpoint, args = app.url_map.bind("localhost").match(path, method="GET")
        except HTTPException:
            return False
        if endpoint != "static":
            return True
        found = safe_join(app.static_folder, args.get("filename", ""))
        return bool(found) and Path(found).is_file()

    @app.errorhandler(405)
    def http_405(exc):
        # v6-C7d: a POST or PUT to a removed endpoint (championships, the email settings) is "not found", like a GET;
        # a wrong method on a route that exists stays 405.
        if not route_exists(request.path):
            return jsonify({"error": "Not found"}), 404
        return jsonify({"error": exc.description or exc.name}), 405

    @app.errorhandler(HTTPException)
    def http_error(exc):
        # Wrong method (405), bad request body (400) and similar keep their own status code.
        return jsonify({"error": exc.description or exc.name}), exc.code

    @app.errorhandler(Exception)
    def unexpected(exc):
        log.exception("Unexpected error")
        return jsonify({"error": "An unexpected error occurred"}), 500

    return app


def secret_key(folder: Path) -> str:
    """Session signing key: TFA_SECRET env var, or a random key kept in a file next to the database
    (so people stay signed in after a server restart). Never commit that file."""
    if os.environ.get("TFA_SECRET"):
        return os.environ["TFA_SECRET"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


app = None  # created on demand by run.py / tests (creating it seeds the database)
