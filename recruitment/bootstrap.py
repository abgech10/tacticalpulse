"""
Start-up work of the recruitment service (v6-C8), done over signed HTTP calls to the web app (recruitment/webapp.py):

1. The player catalogue: the players and clubs Recruitment shows (name, age, role, price, overall, club...), copied
   into recruitment.db. The web app sends the fingerprint of its catalogue with every request it forwards, and the
   copy is refreshed when that fingerprint differs from the saved one. (The web app's players only change when it
   prepares its database at start, so in practice this happens once, and again after a new dataset.)

2. The one-time copy of the recruitment rows that builds up to v6-C7d kept in football.db: recruitment_versions,
   recruitment_scores, recruitment_syncs and recruitment_shortlist. It is NON-DESTRUCTIVE: the web app keeps its rows
   (they are marked "moved" in its meta table and no longer written); this service reads them through the web app's
   export endpoint, page by page, checks the row counts, and writes them in ONE transaction, keeping every id. The
   counts are kept in this database's meta table (key legacy_copy). If recruitment.db already holds recruitment rows
   (restored from a backup, say), nothing is copied and the reason is recorded instead.

In Docker Compose this service starts before the web app, so a background thread retries until the web app answers.
A request that arrives first does the same work itself: the web app forwarded it, so the web app is up.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Dict, Iterable, Optional

from recruitment import config, store
from recruitment.db import LEGACY_TABLES, connect, get_meta, set_meta
from recruitment.errors import Unavailable
from recruitment.webapp import WebApp, WebAppError

log = logging.getLogger("tfa.recruitment")

CATALOGUE_HEADER = "X-TFA-Catalogue"
PLAYER_COLUMNS = ("id", "team_id", "name", "age", "role", "price", "overall", "sofifa_id", "positions")
TEAM_COLUMNS = ("id", "name")


def refresh_catalogue(conn, webapp: WebApp, known: Optional[str]) -> str:
    """Copy the web app's catalogue unless it is unchanged. Returns the fingerprint now saved."""
    try:
        data = webapp.catalogue(known)
    except WebAppError as e:
        raise Unavailable(f"the catalogue could not be read ({e.status})") from None
    if data.get("unchanged") and known:
        return known
    if tuple(data["columns"]["players"]) != PLAYER_COLUMNS or tuple(data["columns"]["teams"]) != TEAM_COLUMNS:
        raise Unavailable("the web app's catalogue has unexpected columns")
    try:
        conn.execute("DELETE FROM teams")
        conn.executemany(f"INSERT INTO teams({', '.join(TEAM_COLUMNS)}) VALUES (?, ?)", data["teams"])
        conn.execute("DELETE FROM players")
        conn.executemany(f"INSERT INTO players({', '.join(PLAYER_COLUMNS)}) VALUES ({', '.join('?' * len(PLAYER_COLUMNS))})",
                         data["players"])
        set_meta(conn, "catalogue_fingerprint", data["fingerprint"])
        set_meta(conn, "catalogue_counts", json.dumps({"players": len(data["players"]), "teams": len(data["teams"]),
                                                       "copied_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    log.info("Player catalogue copied from the web app: %s players, %s clubs", f"{len(data['players']):,}",
             f"{len(data['teams']):,}")
    return data["fingerprint"]


def _read_table(webapp: WebApp, table: str, page: int) -> Dict[str, Any]:
    rows, after, total, columns = [], 0, None, None
    while True:
        try:
            part = webapp.export(table, after, page)
        except WebAppError as e:
            raise Unavailable(f"the web app's export of {table} failed ({e.status})") from None
        if part.get("missing"):
            return {"missing": True, "rows": [], "total": 0}
        if columns is None:
            columns = part["columns"]
            unknown = [c for c in LEGACY_TABLES[table] if c not in columns]
            if unknown:
                raise Unavailable(f"football.db's {table} has no column {', '.join(unknown)}")
        total = part["total"]
        index = [columns.index(c) for c in LEGACY_TABLES[table]]
        rows.extend([r[i] for i in index] for r in part["rows"])
        if part["next"] is None:
            break
        after = part["next"]
    if len(rows) != total:
        raise Unavailable(f"{table}: read {len(rows)} rows of {total}")
    return {"missing": False, "rows": rows, "total": total}


def copy_legacy(conn, webapp: WebApp, page: int = config.EXPORT_PAGE) -> Dict[str, Any]:
    """The one-time, non-destructive copy of football.db's recruitment rows (read over HTTP)."""
    have = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in LEGACY_TABLES}
    if any(have.values()):
        record = {"copied": False, "reason": "recruitment.db already had recruitment rows", "rows_here": have,
                  "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        set_meta(conn, "legacy_copy", json.dumps(record))
        conn.commit()
        log.warning("Recruitment rows were not copied from football.db: recruitment.db already has some %s", have)
        return record
    read = {t: _read_table(webapp, t, page) for t in LEGACY_TABLES}       # everything read before anything is written
    try:
        for table, columns in LEGACY_TABLES.items():
            if read[table]["rows"]:
                conn.executemany(f"INSERT INTO {table}({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                                 read[table]["rows"])
        copied = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in LEGACY_TABLES}
        source = {t: read[t]["total"] for t in LEGACY_TABLES}
        if copied != source:
            raise RuntimeError(f"row counts differ after the copy: {copied} != {source}")
        record = {"copied": True, "from": "football.db, through the web app's export", "rows": copied,
                  "missing_in_football_db": [t for t in LEGACY_TABLES if read[t]["missing"]],
                  "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        set_meta(conn, "legacy_copy", json.dumps(record))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if store.fail_interrupted(conn):                     # a sync left running by a stopped v6-C7d server
        log.info("A recruitment sync copied as running was marked failed (interrupted by a restart)")
    log.info("Recruitment rows copied from football.db (kept there): %s", record["rows"])
    return record


class Bootstrap:
    """Makes sure the catalogue and the one-time copy are in place before a request is served."""

    def __init__(self, db_path, webapp: WebApp, retry_waits: Iterable[float] = config.BOOTSTRAP_RETRY_S):
        self.db_path = str(db_path)
        self.webapp = webapp
        self.retry_waits = tuple(retry_waits)
        self.lock = threading.Lock()
        self.fingerprint: Optional[str] = None
        self.ready = False
        self._thread: Optional[threading.Thread] = None

    def ensure(self, hint: Optional[str] = None) -> None:
        """Raises Unavailable when the web app cannot be asked now. `hint`: the fingerprint the web app sent."""
        if self.ready and (not hint or hint == self.fingerprint):
            return
        with self.lock:
            if self.ready and (not hint or hint == self.fingerprint):
                return
            conn = connect(self.db_path)
            try:
                known = get_meta(conn, "catalogue_fingerprint")
                if known is None or (hint and hint != known):
                    known = refresh_catalogue(conn, self.webapp, known)
                if get_meta(conn, "legacy_copy") is None:
                    copy_legacy(conn, self.webapp)
                self.fingerprint, self.ready = known, True
            finally:
                conn.close()

    def start_background(self) -> None:
        """Retry the start-up work until the web app answers (it may start after this service)."""
        def run():
            waits = list(self.retry_waits) or [30]
            attempt = 0
            while not self.ready:
                try:
                    self.ensure()
                    return
                except Unavailable as e:
                    wait = waits[min(attempt, len(waits) - 1)]
                    log.info("Waiting for the web app (%s); next try in %ss", e, wait)
                except Exception:
                    wait = waits[min(attempt, len(waits) - 1)]
                    log.exception("Start-up work failed; next try in %ss", wait)
                attempt += 1
                time.sleep(wait)
        self._thread = threading.Thread(target=run, daemon=True, name="recruitment-bootstrap")
        self._thread.start()
