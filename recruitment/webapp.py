"""
The recruitment service's client for the web app (v6-C8). Everything Recruitment needs that the web app owns comes
through here, over HTTP, signed with shared/signing.py; this service never opens the web app's database.

    GET  /internal/squad?fit=<player_id>        a manager's budget and squad (the squad-fit check), as that manager
    POST /internal/squad/buy                    sign a player: the web app runs squad_service.buy() with every rule
    GET  /internal/catalogue[?fingerprint=..]   the players and clubs Recruitment shows (as "service")
    GET  /internal/recruitment/export?table=..  the one-time copy of the recruitment rows in football.db (as "service")

A transport is a function (method, url, headers, body, timeout) -> (status, headers, body bytes) that raises OSError
when the web app cannot be reached. The default one uses the standard library, never a proxy and never a redirect;
tests pass one that calls the web app's Flask test client in the same process.
"""
from __future__ import annotations

import http.client
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from recruitment import config
from recruitment.errors import Unavailable
from shared import signing

log = logging.getLogger("tfa.recruitment.webapp")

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


class WebAppError(Exception):
    """The web app answered with an error status that is not "unreachable" (e.g. 404 for an unknown manager)."""

    def __init__(self, status: int, payload: Any):
        self.status, self.payload = status, payload
        super().__init__(f"web app answered {status}")


class WebApp:
    def __init__(self, base_url: str = config.MAIN_URL, secret: Optional[bytes] = None,
                 transport: Optional[Transport] = None, timeout: float = config.WEBAPP_TIMEOUT_S):
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.transport = transport or urllib_transport
        self.timeout = timeout

    def call(self, method: str, path: str, user: str, query: Optional[Dict[str, Any]] = None,
             payload: Any = None, timeout: Optional[float] = None) -> Tuple[int, Any]:
        """(status, JSON body). Raises Unavailable when the web app cannot be reached, answers 5xx, or refuses the
        signature (401: TFA_INTERNAL_SECRET differs between the services)."""
        if not self.secret:
            raise Unavailable("TFA_INTERNAL_SECRET is not set")
        qs = urllib.parse.urlencode({k: v for k, v in (query or {}).items() if v is not None})
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": "application/json",
                   **signing.sign(self.secret, user, method, signing.target(path, qs), body)}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        url = self.base_url + urllib.parse.quote(path) + (f"?{qs}" if qs else "")
        try:
            status, _headers, raw = self.transport(method, url, headers, body, timeout or self.timeout)
        except (OSError, ValueError, http.client.HTTPException) as e:   # refused, reset, DNS, timeout, cut off
            log.warning("The web app could not be reached (%s %s: %s)", method, path, type(e).__name__)
            raise Unavailable("the web app could not be reached") from None
        if status == 401:
            log.error("The web app refused this service's signature on %s %s: check that TFA_INTERNAL_SECRET is the "
                      "same for both services", method, path)
            raise Unavailable("signature refused by the web app")
        if status >= 500:
            log.warning("The web app answered %s to %s %s", status, method, path)
            raise Unavailable(f"the web app answered {status}")
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            log.warning("The web app answered %s %s with something that is not JSON", method, path)
            raise Unavailable("the web app answered something that is not JSON") from None
        return status, data

    def _ok(self, status: int, data: Any) -> Any:
        if status != 200:
            raise WebAppError(status, data)
        return data

    # ---------------------------------------------------------------- as the signed-in manager
    def squad(self, user_id: int, fit: Optional[int] = None) -> Dict[str, Any]:
        return self._ok(*self.call("GET", "/internal/squad", str(user_id), {"fit": fit}))

    def buy(self, user_id: int, payload: Any) -> Tuple[int, Any]:
        """The web app's own answer to the sign-up (status and body), passed on unchanged."""
        return self.call("POST", "/internal/squad/buy", str(user_id), payload=payload)

    # ---------------------------------------------------------------- as the service
    def catalogue(self, known: Optional[str] = None) -> Dict[str, Any]:
        return self._ok(*self.call("GET", "/internal/catalogue", signing.SERVICE_USER, {"fingerprint": known},
                                   timeout=max(self.timeout, 30.0)))

    def export(self, table: str, after: int, limit: int) -> Dict[str, Any]:
        return self._ok(*self.call("GET", "/internal/recruitment/export", signing.SERVICE_USER,
                                   {"table": table, "after": after, "limit": limit}, timeout=max(self.timeout, 30.0)))
