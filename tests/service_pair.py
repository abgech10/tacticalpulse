"""
Test harness (v6-C8): the web app and the recruitment service, both in this process, joined by in-process
transports. Every call goes through both real Flask apps exactly as over HTTP (the web app's gateway signs it, the
recruitment service checks the signature, and the other way round), but no socket is opened: a transport hands the
request to the other app's test client. Setting `down` on a transport makes it fail like a stopped container
(connection refused).
"""
from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from backend.main import create_app as create_web_app
from recruitment.app import create_app as create_recruitment_app

SECRET = "test-only-internal-secret-0123456789"   # tests only; the services read TFA_INTERNAL_SECRET from the environment


class WsgiTransport:
    """(method, url, headers, body, timeout) -> (status, headers, body), through `app`'s test client."""

    def __init__(self, app=None):
        self.app = app
        self.down = False
        self.calls: List[Tuple[str, str]] = []
        self.headers: List[Dict[str, str]] = []

    def __call__(self, method: str, url: str, headers: Dict[str, str], body: bytes, timeout: float):
        if self.down or self.app is None:
            raise ConnectionRefusedError(111, "Connection refused (test: the service is stopped)")
        parts = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parts.path)
        self.calls.append((method, path + (f"?{parts.query}" if parts.query else "")))
        self.headers.append(dict(headers))
        resp = self.app.test_client().open(path, method=method, query_string=parts.query, headers=headers,
                                           data=body or None)
        return resp.status_code, dict(resp.headers.items()), resp.get_data()


def make_pair(web_db, recruitment_db, recruitment_source=None, auto_seed: bool = False, csv_path=None,
              web_secret: Optional[str] = SECRET, recruitment_secret: Optional[str] = SECRET):
    """The two apps, wired to each other. The web app gets attributes recruitment_app, to_recruitment and to_web."""
    to_recruitment, to_web = WsgiTransport(), WsgiTransport()
    rapp = create_recruitment_app(db_path=recruitment_db, recruitment_source=recruitment_source,
                                  webapp_transport=to_web, internal_secret=recruitment_secret,
                                  main_url="http://main.test", background=False)
    web = create_web_app(db_path=web_db, csv_path=csv_path, auto_seed=auto_seed, recruitment_transport=to_recruitment,
                         internal_secret=web_secret, recruitment_url="http://recruitment.test")
    to_recruitment.app, to_web.app = rapp, web
    web.recruitment_app, web.to_recruitment, web.to_web = rapp, to_recruitment, to_web
    return web, rapp


_WEB_DB: Dict[str, str] = {}


def register(recruitment_db, web_db) -> None:
    """Which web app database goes with a recruitment database (for create_app below)."""
    _WEB_DB[str(recruitment_db)] = str(web_db)


def create_app(db_path=None, csv_path=None, auto_seed: bool = True, recruitment_source=None):
    """The monolith's create_app(db_path=..., recruitment_source=...) as the recruitment tests use it: `db_path` is the
    recruitment service's database, the web app's is the one registered for it. Returns the web app (the browser's
    side), after the recruitment service's start-up work (the catalogue copy) is done, as a first request would."""
    web, rapp = make_pair(_WEB_DB[str(db_path)], db_path, recruitment_source, auto_seed=auto_seed, csv_path=csv_path)
    rapp.extensions["recruitment_bootstrap"].ensure()
    return web


def web_db_of(recruitment_db) -> Path:
    return Path(_WEB_DB[str(recruitment_db)])
