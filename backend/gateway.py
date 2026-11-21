"""
The web app's side of the recruitment service (v6-C8).

The browser still calls /api/recruitment/*; the web app checks that the manager is signed in and forwards the request,
unchanged, to the recruitment service (TFA_RECRUITMENT_URL; in Docker Compose http://recruitment:5001), with the
signed X-TFA-User header of shared/signing.py (keyed with TFA_INTERNAL_SECRET from the environment). The session
cookie is never forwarded. The answer comes back unchanged.

The routes and their methods are listed here, so a wrong method or an unknown path gets the same 405 or 404 as
before, without asking the recruitment service.

When the recruitment service is down (refused, timed out, not configured, or refusing the signature) the answer is
503 {"error": "Recruitment is temporarily unavailable", "unavailable": true}; nothing else in the web app depends on
it. Its connection settings never come from the request.
"""
from __future__ import annotations

import http.client
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from flask import Blueprint, Response, current_app, g, jsonify, request, session

from backend.services.errors import Unauthorized
from shared import signing

log = logging.getLogger("tfa.gateway")

ROUTES = (("/status", ("GET",)), ("/sync", ("GET", "POST")), ("/players", ("GET",)),
          ("/players/<int:player_id>", ("GET",)), ("/scatter", ("GET",)), ("/shortlist", ("GET", "POST")),
          ("/shortlist/<int:player_id>", ("PUT", "DELETE")), ("/sign", ("POST",)), ("/meta", ("GET",)))
UNAVAILABLE = {"error": "Recruitment is temporarily unavailable", "unavailable": True}
FORWARD_TIMEOUT_S = 25.0     # GUESS: a status check alone may wait 10 s for a waking Databricks warehouse
META_TIMEOUT_S = 2.0         # GUESS: /api/meta asks the service for its build, briefly ...
META_CACHE_S = 15.0          # GUESS: ... and reuses the answer this long
CATALOGUE_HEADER = "X-TFA-Catalogue"
PASSED_BACK = ("Content-Type", "Retry-After", "X-TFA-Build")

Transport = Callable[[str, str, Dict[str, str], bytes, float], Tuple[int, Dict[str, str], bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):   # a signed call is never sent anywhere else
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def urllib_transport(method: str, url: str, headers: Dict[str, str], body: bytes,
                     timeout: float) -> Tuple[int, Dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body if body or method not in ("GET", "HEAD") else None, method=method,
                                 headers=headers)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as e:                  # an answer with an error status is still an answer
        try:
            return e.code, dict(e.headers.items()), e.read()
        finally:
            e.close()


class ServiceDown(Exception):
    pass


class RecruitmentClient:
    def __init__(self, base_url: str, secret: Optional[bytes], transport: Optional[Transport] = None,
                 timeout: float = FORWARD_TIMEOUT_S):
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.transport = transport or urllib_transport
        self.timeout = timeout
        self._meta: Tuple[float, Dict[str, Any]] = (-1e9, {})

    @property
    def configured(self) -> bool:
        return bool(self.secret) and bool(self.base_url)

    def request(self, method: str, path: str, query: bytes, body: bytes, user: str, headers: Dict[str, str],
                timeout: Optional[float] = None) -> Tuple[int, Dict[str, str], bytes]:
        if not self.configured:
            raise ServiceDown(f"{signing.SECRET_ENV} is not set")
        out = {**headers, **signing.sign(self.secret, user, method, signing.target(path, query), body)}
        url = self.base_url + urllib.parse.quote(path) + (f"?{query.decode('latin-1')}" if query else "")
        try:
            status, resp_headers, raw = self.transport(method, url, out, body, timeout or self.timeout)
        except (OSError, ValueError, http.client.HTTPException) as e:   # refused, reset, DNS, timeout, cut off
            raise ServiceDown(type(e).__name__) from None
        if status == 401:
            log.error("The recruitment service refused the web app's signature (%s %s): check that %s is the same "
                      "for both services", method, path, signing.SECRET_ENV)
            raise ServiceDown("signature refused")
        return status, resp_headers, raw

    def service_meta(self) -> Dict[str, Any]:
        """The recruitment service's build for /api/meta: {"available", "build"}; asked briefly, reused a while."""
        if not self.configured:
            return {"available": False, "build": None, "configured": False}
        at, cached = self._meta
        if time.monotonic() - at < META_CACHE_S:
            return cached
        try:
            status, _h, raw = self.transport("GET", self.base_url + "/api/meta", {"Accept": "application/json"}, b"",
                                             META_TIMEOUT_S)
            data = json.loads(raw.decode("utf-8")) if status == 200 else {}
            result = {"available": status == 200, "build": data.get("build"), "configured": True}
        except (OSError, ValueError, http.client.HTTPException):
            result = {"available": False, "build": None, "configured": True}
        self._meta = (time.monotonic(), result)
        return result


gateway = Blueprint("recruitment_gateway", __name__, url_prefix="/api/recruitment")


def unavailable(reason: str):
    log.warning("Recruitment is unavailable (%s %s): %s", request.method, request.path, reason)
    return jsonify(UNAVAILABLE), 503


def forward(**_kwargs):
    user_id = session.get("user_id")
    if not user_id or g.conn_factory().execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise Unauthorized("Please sign in")                 # the same answer as before (login_required)
    client: RecruitmentClient = current_app.extensions["recruitment_client"]
    method = "GET" if request.method == "HEAD" else request.method
    body = request.get_data(cache=True)
    headers = {"Accept": "application/json"}
    if request.content_type:
        headers["Content-Type"] = request.content_type
    from backend.api_internal import catalogue
    try:
        headers[CATALOGUE_HEADER] = catalogue(g.conn_factory())["fingerprint"]
        status, resp_headers, raw = client.request(method, request.path, request.query_string, body, str(int(user_id)),
                                                   headers)
    except ServiceDown as e:
        return unavailable(str(e))
    resp = Response(raw, status=status)
    for name in PASSED_BACK:
        value = next((v for k, v in resp_headers.items() if k.lower() == name.lower()), None)
        if value is not None:
            resp.headers[name] = value
    return resp


for _rule, _methods in ROUTES:
    gateway.add_url_rule(_rule, endpoint="forward" + _rule.replace("/", "_").replace("<int:", "").replace(">", ""),
                         view_func=forward, methods=list(_methods))
