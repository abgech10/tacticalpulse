"""
Where the recruitment scores come from (chunk 6).

The app never trains or runs the valuation model. The owner's Databricks notebooks write one row per
player per model version to a table; a ScoreSource reads the newest version of it.

  DatabricksSource  the live table on a Databricks SQL warehouse (databricks-sql-connector, imported
                    lazily, so the app and the tests run without the package installed)
  FileSource        a CSV with the same 13 columns (tests, offline demo, manual fallback)
  FakeSource        in-memory rows with injectable failures and delays (tests)

Every failure is a SourceError with one of the categories in STATES. The message people see is written
here; the raw exception text never leaves this module except, with secrets removed, in the server log.
"""
from __future__ import annotations

import csv
import os
import re
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

COLUMNS = ("sofifa_id", "short_name", "age", "position_group", "market_value_eur", "model_value_eur",
           "value_gap_pct", "cluster_id", "cluster_name", "is_anomaly", "is_goalkeeper", "model_version",
           "scored_at")
ENV_HOST, ENV_HTTP_PATH, ENV_TOKEN = "DATABRICKS_HOST", "DATABRICKS_HTTP_PATH", "DATABRICKS_TOKEN"
ENV_TABLE, ENV_FILE = "RECRUITMENT_TABLE", "RECRUITMENT_SOURCE_FILE"
DEFAULT_TABLE = "recruitment_scores"
TABLE_PATTERN = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+){0,2}$")      # from the brief
STATES = ("ok", "not_configured", "auth_failed", "table_not_found", "timeout", "unreachable", "error")
FETCH_BATCH = 5000            # GUESS: rows per fetchmany call (one progress update per batch)

_MESSAGES = {
    "not_configured": "Databricks is not configured.",
    "auth_failed": "Databricks refused the credentials. Check DATABRICKS_TOKEN and that it may read the table.",
    "table_not_found": "The scores table was not found. Check RECRUITMENT_TABLE.",
    "timeout": "Databricks did not answer in time. The SQL warehouse may be starting; try again in a minute.",
    "unreachable": "Databricks could not be reached. Check the network and DATABRICKS_HOST.",
    "error": "Databricks returned an error. The server log has the details (with secrets removed).",
}


class SourceError(Exception):
    """A failure of the score source, in a category the page can explain. `detail` (secrets removed)
    is for the server log only and is never sent to the browser or stored."""

    def __init__(self, category: str, message: Optional[str] = None, missing: Optional[List[str]] = None,
                 detail: Optional[str] = None):
        assert category in STATES and category != "ok", category
        self.category = category
        self.message = message or _MESSAGES[category]
        self.missing = list(missing or [])
        self.detail = detail
        super().__init__(self.message)


@dataclass(frozen=True)
class VersionInfo:
    version: str
    scored_at: str

    def to_dict(self) -> Dict[str, str]:
        return {"version": self.version, "scored_at": self.scored_at}


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def newest(pairs: Iterable[Tuple[str, str]]) -> Optional[VersionInfo]:
    """The newest version is the one with the greatest (scored_at, model_version)."""
    best = None
    for version, scored_at in pairs:
        key = (as_text(scored_at), as_text(version))
        if best is None or key > best:
            best = key
    return None if best is None else VersionInfo(version=best[1], scored_at=best[0])


def run_with_deadline(fn: Callable[[], Any], seconds: float) -> Any:
    """Run fn in a worker thread and give up after `seconds` (the connector has no timeout argument).
    A call that times out keeps running in the background (daemon thread); its result is discarded."""
    box: Dict[str, Any] = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as exc:          # handed to the caller below
            box["error"] = exc

    t = threading.Thread(target=work, daemon=True, name="recruitment-source")
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise SourceError("timeout", f"The score source did not answer within {seconds:g} s. A stopped SQL "
                                     "warehouse can take a while to start; try again in a minute.")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def mask_host(host: str) -> str:
    """dbc-a1b2c3d4-e5f6.cloud.databricks.com -> dbc-****.cloud.databricks.com"""
    host = normalize_host(host)
    if not host:
        return ""
    first, _, rest = host.partition(".")
    shown = (first.split("-")[0] + "-****") if "-" in first else (first[:2] + "****")
    return shown + ("." + rest if rest else "")


def normalize_host(host: Optional[str]) -> str:
    host = (host or "").strip()
    host = re.sub(r"^[a-z]+://", "", host, flags=re.I)
    return host.split("/")[0].strip()


def redact(text: str, secrets: Iterable[str]) -> str:
    """Remove secrets (token, host, HTTP path) and anything that looks like a token from a message."""
    out = str(text)
    for secret in sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True):
        out = out.replace(secret, "***")
    out = re.sub(r"dapi[0-9a-zA-Z\-]{8,}", "***", out)
    out = re.sub(r"(?i)(bearer|token|access_token)([\s:=\"']+)[^\s\"',;]+", r"\1\2***", out)
    return out


_PATTERNS = (
    ("table_not_found", ("table_or_view_not_found", "table or view not found", "schema_not_found",
                         "cannot be found", "no such table")),
    ("auth_failed", ("401", "403", "unauthorized", "unauthenticated", "forbidden", "invalid access token",
                     "invalid token", "permission_denied", "permission denied", "authentication",
                     "credential was not sent")),
    ("timeout", ("timed out", "timeout", "time out")),
    ("unreachable", ("name or service not known", "nodename nor servname", "getaddrinfo", "failed to establish",
                     "connection refused", "max retries exceeded", "newconnectionerror", "connectionerror",
                     "no route to host", "network is unreachable", "temporary failure in name resolution",
                     "connection reset", "sslerror", "certificate verify failed")),
)


def categorize(exc: BaseException) -> str:
    """Map a connector exception to a category by its type and message (verified only with fakes: the
    owner's live check confirms the real messages)."""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(exc, (ConnectionError, socket.gaierror)):
        return "unreachable"
    text = f"{type(exc).__name__} {exc}".lower()
    for category, needles in _PATTERNS:
        if any(n in text for n in needles):
            return category
    return "error"


class ScoreSource:
    kind = "base"

    def describe(self) -> Dict[str, Any]:
        return {"kind": self.kind}

    def cache_key(self) -> str:
        return self.kind

    def latest_version(self, timeout: float) -> VersionInfo:
        raise NotImplementedError

    def fetch(self, version: str, timeout: float, on_progress: Optional[Callable[[int], None]] = None) -> List[Dict[str, Any]]:
        raise NotImplementedError


# ----------------------------------------------------------------------------- Databricks
class DatabricksSource(ScoreSource):
    kind = "databricks"

    def __init__(self, host: str = "", http_path: str = "", token: str = "", table: str = DEFAULT_TABLE,
                 missing: Optional[List[str]] = None, connect: Optional[Callable[..., Any]] = None):
        self.host = normalize_host(host)
        self.http_path = (http_path or "").strip()
        self._token = (token or "").strip()
        self.table = (table or DEFAULT_TABLE).strip()
        self.missing = list(missing or [])
        self._connect = connect                       # injectable for tests (a fake connector)

    @classmethod
    def from_env(cls, env=None, connect=None) -> "DatabricksSource":
        env = os.environ if env is None else env
        missing = [name for name in (ENV_HOST, ENV_HTTP_PATH, ENV_TOKEN) if not (env.get(name) or "").strip()]
        return cls(env.get(ENV_HOST, ""), env.get(ENV_HTTP_PATH, ""), env.get(ENV_TOKEN, ""),
                   env.get(ENV_TABLE) or DEFAULT_TABLE, missing, connect)

    def __repr__(self) -> str:                         # never shows the token or the host
        return f"DatabricksSource(host={mask_host(self.host)!r}, table={self.table!r})"

    def describe(self) -> Dict[str, Any]:
        return {"kind": self.kind, "host": mask_host(self.host), "table": self.table,
                "configured": not self.missing}

    def cache_key(self) -> str:
        return f"databricks:{hash((self.host, self.http_path, self.table, self._token))}"

    def _secrets(self) -> List[str]:
        warehouse = self.http_path.rstrip("/").split("/")[-1] if self.http_path else ""
        return [self._token, self.host, self.http_path, warehouse]

    def _ready(self) -> Callable[..., Any]:
        if self.missing:
            raise SourceError("not_configured", "Databricks is not configured: set " + ", ".join(self.missing)
                              + " and restart the server.", missing=self.missing)
        if not TABLE_PATTERN.match(self.table):
            raise SourceError("not_configured", "RECRUITMENT_TABLE is not a valid table name (letters, digits and "
                              "underscores, up to catalog.schema.table).", missing=[ENV_TABLE])
        if self._connect is not None:
            return self._connect
        try:
            from databricks import sql                 # lazy: the app runs without the package
        except ImportError:
            raise SourceError("not_configured", "The databricks-sql-connector package is not installed "
                              "(pip install -r requirements.txt).", missing=["databricks-sql-connector"])
        return sql.connect

    def quoted_table(self) -> str:
        return ".".join(f"`{part}`" for part in self.table.split("."))

    def _query(self, statement: str, parameters: Optional[List[Any]], timeout: float,
               on_progress: Optional[Callable[[int], None]] = None) -> List[Dict[str, Any]]:
        connect = self._ready()

        def work():
            # use_cloud_fetch=False keeps results inline, so pyarrow is not needed
            with connect(server_hostname=self.host, http_path=self.http_path, access_token=self._token,
                         use_cloud_fetch=False) as connection:
                with connection.cursor() as cursor:
                    if parameters:
                        cursor.execute(statement, parameters=parameters)
                    else:
                        cursor.execute(statement)
                    names = [d[0] for d in cursor.description]
                    rows: List[Dict[str, Any]] = []
                    while True:
                        batch = cursor.fetchmany(FETCH_BATCH)
                        if not batch:
                            break
                        rows.extend(dict(zip(names, row)) for row in batch)
                        if on_progress:
                            on_progress(len(rows))
                    return rows

        try:
            return run_with_deadline(work, timeout)
        except SourceError:
            raise
        except Exception as exc:
            category = categorize(exc)
            message = None
            if category == "table_not_found":
                message = f"The table {self.table} was not found. Check RECRUITMENT_TABLE."
            raise SourceError(category, message, detail=redact(f"{type(exc).__name__}: {exc}", self._secrets()))

    def latest_version(self, timeout: float) -> VersionInfo:
        rows = self._query(f"SELECT model_version, MAX(scored_at) AS latest_scored_at FROM {self.quoted_table()} "
                           "GROUP BY model_version ORDER BY latest_scored_at DESC, model_version DESC LIMIT 1",
                           None, timeout)
        info = newest((r.get("model_version"), r.get("latest_scored_at")) for r in rows)
        if info is None:
            raise SourceError("table_not_found", f"The table {self.table} has no rows.")
        return info

    def fetch(self, version, timeout, on_progress=None):
        return self._query(f"SELECT * FROM {self.quoted_table()} WHERE model_version = ?", [version], timeout,
                           on_progress)


# ----------------------------------------------------------------------------- file (CSV)
class FileSource(ScoreSource):
    """A CSV with the 13 columns; it may hold several versions (rows with different model_version)."""
    kind = "file"

    def __init__(self, path):
        self.path = Path(path)
        self._cache: Optional[Tuple[Tuple[int, int], List[Dict[str, str]]]] = None
        self._lock = threading.Lock()

    def describe(self) -> Dict[str, Any]:
        return {"kind": self.kind, "file": self.path.name}

    def cache_key(self) -> str:
        return f"file:{self.path}"

    def _rows(self) -> List[Dict[str, str]]:
        try:
            st = self.path.stat()
        except OSError:
            raise SourceError("unreachable", f"The score file {self.path.name} could not be found.")
        key = (st.st_mtime_ns, st.st_size)
        with self._lock:
            if self._cache and self._cache[0] == key:
                return self._cache[1]
            try:
                with open(self.path, newline="", encoding="utf-8") as fh:
                    rows = list(csv.DictReader(fh))
            except (OSError, csv.Error, UnicodeDecodeError):
                raise SourceError("error", f"The score file {self.path.name} could not be read as a CSV.")
            self._cache = (key, rows)
            return rows

    def latest_version(self, timeout):
        info = newest((r.get("model_version"), r.get("scored_at")) for r in self._rows())
        if info is None:
            raise SourceError("table_not_found", f"The score file {self.path.name} has no rows.")
        return info

    def fetch(self, version, timeout, on_progress=None):
        rows = [r for r in self._rows() if r.get("model_version") == version]
        if on_progress:
            on_progress(len(rows))
        return rows


# ----------------------------------------------------------------------------- fake (tests)
class FakeSource(ScoreSource):
    """Versions held in memory. `error` / `fetch_error`: a category to raise; `delay`: seconds per call
    (with run_with_deadline, so a delay longer than the deadline gives 'timeout')."""
    kind = "fake"

    def __init__(self, versions: Optional[Dict[str, List[Dict[str, Any]]]] = None, error: Optional[str] = None,
                 fetch_error: Optional[str] = None, delay: float = 0.0, detail: Optional[str] = None):
        self.versions = dict(versions or {})
        self.error, self.fetch_error, self.delay, self.detail = error, fetch_error, delay, detail
        self.calls = {"latest": 0, "fetch": 0}

    def describe(self):
        return {"kind": self.kind, "name": "test rows"}

    def cache_key(self):
        return f"fake:{id(self)}"

    def _call(self, fn, timeout, error):
        def work():
            if self.delay:
                threading.Event().wait(self.delay)
            if error:
                raise SourceError(error, detail=self.detail)
            return fn()
        return run_with_deadline(work, timeout)

    def latest_version(self, timeout):
        self.calls["latest"] += 1

        def pick():
            info = newest((v, rows[0].get("scored_at") if rows else "") for v, rows in self.versions.items())
            if info is None:
                raise SourceError("table_not_found", "The test source has no rows.")
            return info
        return self._call(pick, timeout, self.error)

    def fetch(self, version, timeout, on_progress=None):
        self.calls["fetch"] += 1
        rows = list(self.versions.get(version, []))
        out = self._call(lambda: rows, timeout, self.fetch_error or self.error)
        if on_progress:
            on_progress(len(out))
        return out


def source_from_env(env=None) -> ScoreSource:
    """RECRUITMENT_SOURCE_FILE (a CSV) for offline demos, otherwise the Databricks table."""
    env = os.environ if env is None else env
    path = (env.get(ENV_FILE) or "").strip()
    if path:
        return FileSource(path)
    return DatabricksSource.from_env(env)
