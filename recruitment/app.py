"""The recruitment service's Flask app (v6-C8). Start it with:  python -m recruitment   ->  http://127.0.0.1:5001"""
from __future__ import annotations

import logging
from typing import Optional

from flask import Flask, g, jsonify
from werkzeug.exceptions import HTTPException

from recruitment import config, db, store
from recruitment.bootstrap import Bootstrap
from recruitment.errors import UNAVAILABLE_MESSAGE, NotFound, Unavailable
from recruitment.service import Runtime
from recruitment.webapp import WebApp, WebAppError
from shared import signing

log = logging.getLogger("tfa.recruitment")
_FROM_ENV = object()


def create_app(db_path=None, recruitment_source=None, webapp_transport=None, internal_secret=_FROM_ENV,
               main_url: Optional[str] = None, background: bool = True) -> Flask:
    """`recruitment_source`: a ScoreSource or a function returning one (tests); default: from the environment.
    `webapp_transport`: how to reach the web app (tests: in the same process); default: HTTP to `main_url`.
    `internal_secret`: tests only; the service reads TFA_INTERNAL_SECRET from the environment.
    `background`: retry the start-up work (catalogue, one-time copy) in a thread until the web app answers."""
    db_path = db_path or config.DB_PATH
    log.info("TacticalPulse recruitment service build %s", config.BUILD)
    db.prepare(db_path)
    conn = db.connect(db_path)
    try:
        if store.fail_interrupted(conn):
            log.info("Recruitment syncs left running by a stopped server were marked failed")
    finally:
        conn.close()

    secret = signing.secret_from_env() if internal_secret is _FROM_ENV else (
        internal_secret.encode("utf-8") if isinstance(internal_secret, str) else internal_secret)
    if not secret:
        log.warning("%s is not set: every Recruitment request will be refused (401) and the web app cannot be asked "
                    "for squads. Set the same value for both services.", signing.SECRET_ENV)

    app = Flask(__name__)
    app.config["DB_PATH"] = str(db_path)
    if recruitment_source is None:
        factory = None                                   # from the environment, read at each use
    elif callable(recruitment_source):
        factory = recruitment_source
    else:
        factory = lambda: recruitment_source
    webapp = WebApp(main_url or config.MAIN_URL, secret, webapp_transport)
    app.extensions["recruitment"] = Runtime(factory)
    app.extensions["recruitment_webapp"] = webapp
    app.extensions["recruitment_secret"] = secret
    app.extensions["recruitment_bootstrap"] = Bootstrap(db_path, webapp)

    from recruitment.api import public, rc_api
    app.register_blueprint(rc_api)
    app.register_blueprint(public)

    @app.after_request
    def build_header(resp):
        resp.headers["X-TFA-Build"] = config.BUILD
        return resp

    @app.teardown_appcontext
    def close_db(_exc):
        c = g.pop("conn", None)
        g.pop("rc_svc", None)
        if c is not None:
            c.close()

    @app.errorhandler(NotFound)
    def not_found(exc):
        return jsonify({"error": str(exc)}), 404

    @app.errorhandler(ValueError)
    def bad_request(exc):
        return jsonify({"error": str(exc)}), 400

    @app.errorhandler(Unavailable)
    def unavailable(exc):
        log.warning("Answered 503: %s", exc)
        return jsonify({"error": UNAVAILABLE_MESSAGE, "unavailable": True}), 503

    @app.errorhandler(WebAppError)
    def webapp_error(exc):
        log.warning("The web app answered %s to a call this service needed", exc.status)
        return jsonify({"error": UNAVAILABLE_MESSAGE, "unavailable": True}), 503

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return jsonify({"error": exc.description or exc.name}), exc.code

    @app.errorhandler(Exception)
    def unexpected(exc):
        log.exception("Unexpected error")
        return jsonify({"error": "An unexpected error occurred"}), 500

    if background and secret:
        app.extensions["recruitment_bootstrap"].start_background()
    return app
