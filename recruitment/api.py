"""
JSON API of the recruitment service (chunk 6; its own service since v6-C8). The paths are the ones the browser has
always used: the web app forwards /api/recruitment/* here unchanged and adds the signed X-TFA-User header.

Every /api/recruitment request must carry a valid signature for a manager (shared/signing.py); without one the answer
is 401 and nothing else happens. Every response is valid JSON (no NaN or Infinity) and carries `meta`: model version,
scored date, source and the label "cross-validated model estimate" (401 answers excepted, as before).

Not signed (nothing private): GET /api/meta (this service's build) and GET /healthz (for Docker).
"""
from __future__ import annotations

import json
import logging

from flask import Blueprint, current_app, g, jsonify, request

from recruitment import config
from recruitment.service import RecruitmentService, clean
from shared import signing

log = logging.getLogger("tfa.recruitment")

rc_api = Blueprint("recruitment_api", __name__, url_prefix="/api/recruitment")
public = Blueprint("recruitment_public", __name__)


def conn():
    if "conn" not in g:
        from recruitment.db import connect
        g.conn = connect(current_app.config["DB_PATH"])
    return g.conn


def svc() -> RecruitmentService:
    if "rc_svc" not in g:
        g.rc_svc = RecruitmentService(conn(), current_app.config["DB_PATH"], current_app.extensions["recruitment"],
                                      current_app.extensions["recruitment_webapp"])
    return g.rc_svc


def uid() -> int:
    return g.user_id


@rc_api.before_request
def signed_requests_only():
    user = signing.verify(current_app.extensions["recruitment_secret"], request.headers, request.method,
                          signing.target(request.path, request.query_string), request.get_data(cache=True))
    if user is None or user == signing.SERVICE_USER:
        log.warning("Refused %s %s: the signature is missing or wrong", request.method, request.path)
        return jsonify({"error": "Missing or wrong signature"}), 401
    g.user_id = int(user)
    if request.method in ("POST", "PUT", "DELETE") and not request.is_json:
        return jsonify({"error": "Send JSON (Content-Type: application/json)"}), 415
    from recruitment.bootstrap import CATALOGUE_HEADER
    current_app.extensions["recruitment_bootstrap"].ensure(request.headers.get(CATALOGUE_HEADER))


@rc_api.after_request
def add_meta(resp):
    if resp.status_code == 401 or resp.mimetype != "application/json":
        return resp
    try:
        data = json.loads(resp.get_data(as_text=True) or "null")      # accepts NaN, which clean() removes
    except ValueError:
        return resp
    if isinstance(data, dict) and "meta" not in data:
        data["meta"] = svc().meta()
    resp.set_data(json.dumps(clean(data), allow_nan=False))
    return resp


@rc_api.get("/status")
def status():
    return jsonify(svc().status(force=request.args.get("force") in ("1", "true")))


@rc_api.post("/sync")
def sync_start():
    out = svc().start_sync(uid())
    running = bool(out["sync"]) and out["sync"]["status"] == "running"
    return jsonify(out), (202 if running else 200)


@rc_api.get("/sync")
def sync_get():
    return jsonify(svc().sync_view())


@rc_api.get("/players")
def players():
    return jsonify(svc().list_players(uid(), request.args.to_dict()))


# ---------------------------------------------------------------- slice 6B: player card, scatter plot, shortlist
@rc_api.get("/players/<int:player_id>")
def player_card(player_id: int):
    return jsonify(svc().card(uid(), player_id))


@rc_api.get("/scatter")
def scatter():
    return jsonify(svc().scatter(uid(), request.args.to_dict()))


@rc_api.get("/shortlist")
def shortlist():
    return jsonify(svc().shortlist(uid()))


@rc_api.post("/shortlist")
def shortlist_add():
    d = request.get_json(silent=True) or {}
    if not isinstance(d, dict):
        raise ValueError("Send a JSON object")
    out = svc().shortlist_add(uid(), d.get("player_id"), d.get("note"))
    return jsonify(out), (201 if out["created"] else 200)


@rc_api.put("/shortlist/<int:player_id>")
def shortlist_note(player_id: int):
    d = request.get_json(silent=True) or {}
    if not isinstance(d, dict):
        raise ValueError("Send a JSON object")
    return jsonify(svc().shortlist_note(uid(), player_id, d.get("note")))


@rc_api.delete("/shortlist/<int:player_id>")
def shortlist_remove(player_id: int):
    return jsonify(svc().shortlist_remove(uid(), player_id))


# ---------------------------------------------------------------- v6-C8
@rc_api.post("/sign")
def sign():
    """Sign from the player card. The web app does it (squad_service.buy(), every rule) and its answer is passed on."""
    d = request.get_json(silent=True)
    status, data = svc().sign(uid(), d if isinstance(d, dict) else {})
    return jsonify(data), status


@rc_api.get("/meta")
def service_meta():
    """This service's build, for the Recruitment page footer (the model's `meta` is added as on every answer)."""
    return jsonify({"service": config.SERVICE, "build": config.BUILD})


@public.get("/api/meta")
def public_meta():
    from recruitment.db import SCHEMA_VERSION
    return jsonify({"service": config.SERVICE, "build": config.BUILD, "schema_version": SCHEMA_VERSION})


@public.get("/healthz")
def healthz():
    return jsonify({"ok": True, "service": config.SERVICE, "build": config.BUILD})
