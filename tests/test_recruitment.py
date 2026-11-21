"""Chunk 6A: recruitment scores - sources, sync and validation, security, status, API, list, timing, upgrade."""
import json
import logging
import math
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend import config
from backend.db.seed_from_csv import seed_database
from recruitment import fixture, store, sync                      # v6-C8: the recruitment service's package
from recruitment.service import CHECK_NOW_MIN_INTERVAL_S, STATUS_CACHE_S, RecruitmentService, Runtime, clean
from recruitment.source import (COLUMNS, STATES, DatabricksSource, FakeSource, FileSource, SourceError, mask_host,
                                newest)
from tests import service_pair
from tests.service_pair import create_app                         # v6-C8: the web app + the recruitment service

TMP = None
FULL_ROWS = None          # the full-size synthetic fixture (18,944 rows), built once


def setUpModule():
    global TMP, FULL_ROWS
    TMP = tempfile.TemporaryDirectory()
    FULL_ROWS = fixture.build_rows()


def tearDownModule():
    TMP.cleanup()


def versioned(rows, version, scored_at):
    return [dict(r, model_version=version, scored_at=scored_at) for r in rows]


def strict(data: bytes):
    def bad(token):
        raise ValueError(f"invalid JSON constant {token}")
    return json.loads(data, parse_constant=bad)


SECRET_TOKEN = "dapiFAKE0123456789abcdef-not-a-real-token"
SECRET_HOST = "dbc-12ab34cd-56ef.cloud.databricks.com"
SECRET_PATH = "/sql/1.0/warehouses/f00dfeedbeef1234"


class FakeConnector:
    """Stands in for databricks.sql.connect. `mode` picks a failure that echoes the secrets back."""

    def __init__(self, mode="ok", rows=None, version="lqm-rf-1", scored_at="2026-11-13"):
        self.mode, self.rows, self.version, self.scored_at = mode, rows or [], version, scored_at
        self.calls, self.statements = [], []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return _Conn(self)


class _Conn:
    def __init__(self, c):
        self.c = c

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return _Cursor(self.c)


class _Cursor(_Conn):
    def execute(self, statement, parameters=None):
        self.c.statements.append((statement, parameters))
        if self.c.mode == "auth":
            raise RuntimeError(f"Error during request to server: 403 Forbidden: Invalid access token {SECRET_TOKEN} "
                               f"for https://{SECRET_HOST}{SECRET_PATH}")
        if self.c.mode == "dns":
            raise RuntimeError(f"HTTPSConnectionPool(host='{SECRET_HOST}', port=443): Max retries exceeded "
                               "(NewConnectionError: Name or service not known)")
        if self.c.mode == "missing_table":
            raise RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] The table or view `recruitment_scores` cannot be found.")
        if "GROUP BY model_version" in statement:
            self._rows = [(self.c.version, self.c.scored_at)]
            self.description = [("model_version",), ("latest_scored_at",)]
        else:
            self._rows = [tuple(r[c] for c in COLUMNS) for r in self.c.rows]
            self.description = [(c,) for c in COLUMNS]

    def fetchmany(self, n):
        out, self._rows = self._rows[:n], self._rows[n:]
        return out


# =============================================================================== pure parts
class Validation(unittest.TestCase):
    def rows(self):
        return [{"sofifa_id": 1, "short_name": "A", "age": 20, "position_group": "MID", "market_value_eur": 1e6,
                 "model_value_eur": 1.2e6, "value_gap_pct": 20.0, "cluster_id": 2,
                 "cluster_name": "Highly Efficient Mid-Tier Talents", "is_anomaly": 0, "is_goalkeeper": 0,
                 "model_version": "v1", "scored_at": "2026-01-01"},
                {"sofifa_id": 2, "short_name": "B", "age": 30, "position_group": "GK", "market_value_eur": "0",
                 "model_value_eur": "250000", "value_gap_pct": "Infinity", "cluster_id": -1,
                 "cluster_name": "Unclustered", "is_anomaly": "0", "is_goalkeeper": "1",
                 "model_version": "v1", "scored_at": "2026-01-01"},
                {"sofifa_id": 3, "short_name": "C", "age": 25, "position_group": "ATT", "market_value_eur": 0.0,
                 "model_value_eur": 90000.0, "value_gap_pct": float("nan"), "cluster_id": 0,
                 "cluster_name": "Development/High-Risk Assets", "is_anomaly": 0, "is_goalkeeper": 0,
                 "model_version": "v1", "scored_at": "2026-01-01"},
                {"sofifa_id": 999, "short_name": "No club", "age": 19, "position_group": "DEF",
                 "market_value_eur": 5e5, "model_value_eur": 6e5, "value_gap_pct": 20.0, "cluster_id": 0,
                 "cluster_name": "Development/High-Risk Assets", "is_anomaly": 0, "is_goalkeeper": 0,
                 "model_version": "v1", "scored_at": "2026-01-01"}]

    def test_valid_rows_zero_and_non_finite_market_skipped_ids(self):
        out = sync.normalize(self.rows())
        scores, counts = sync.match(out, {1: [11], 2: [12], 3: [13]}, 3, "v1")
        by = {s["player_id"]: s for s in scores}
        self.assertAlmostEqual(by[11]["gap_pct"], 20.0)
        self.assertIsNone(by[12]["gap_pct"])            # market 0 + Infinity in the table: no market price
        self.assertIsNone(by[13]["gap_pct"])            # market 0 + NaN in the table: no market price
        self.assertEqual((counts["rows_read"], counts["matched"], counts["skipped_no_app_player"],
                          counts["no_market_price"], counts["unclustered"]), (4, 3, 1, 2, 1))
        self.assertEqual(counts["typical_error_median"], 20.0)

    def test_refusals(self):
        cases = {
            "missing column": [{k: v for k, v in r.items() if k != "cluster_name"} for r in self.rows()],
            "duplicate": self.rows() + [self.rows()[0]],
            "empty": [],
        }
        words = {"missing column": "cluster_name", "duplicate": "more than once", "empty": "no rows"}
        for name, rows in cases.items():
            with self.assertRaises(sync.Refused, msg=name) as ctx:
                sync.normalize(rows)
            self.assertIn(words[name], ctx.exception.reason, name)
        # a bad model value of a player in the app (sofifa_id 1 -> app player 11) refuses the version
        for name, value in (("zero", 0), ("nan", "NaN"), ("infinite", float("inf")), ("missing", ""),
                            ("null", None), ("negative", -5)):
            rows = sync.normalize([dict(self.rows()[0], model_value_eur=value)] + self.rows()[1:])
            with self.assertRaises(sync.Refused, msg=name) as ctx:
                sync.match(rows, {1: [11], 2: [12], 3: [13]}, 3, "v1")
            self.assertIn("1 row for players in the app has a model value that is not a positive finite number "
                          "(for example sofifa_id 1)", ctx.exception.reason, name)

    def test_rows_with_no_app_player_are_skipped_whatever_their_values(self):
        """The first live check: the table leaves the 225 players without a club unscored (fix v6-C6d)."""
        for value in (0, "NaN", float("inf"), "", None, -5):
            rows = self.rows()
            rows[3] = dict(rows[3], model_value_eur=value, value_gap_pct=None, cluster_id=None)   # sofifa_id 999
            scores, counts = sync.match(sync.normalize(rows), {1: [11], 2: [12], 3: [13]}, 3, "v1")
            self.assertEqual((counts["rows_read"], counts["matched"], counts["skipped_no_app_player"]), (4, 3, 1), value)
            self.assertEqual({s["sofifa_id"] for s in scores}, {1, 2, 3})

    def test_match_share_below_the_limit_is_refused(self):
        out = sync.normalize(self.rows())
        with self.assertRaises(sync.Refused) as ctx:
            sync.match(out, {1: [11]}, 20, "v1")                   # 1 of 20 app players scored
        self.assertIn("at least 90%", ctx.exception.reason)
        with self.assertRaises(sync.Refused) as ctx:               # rows, but none for an app player: empty result
            sync.match(out, {}, 3, "v1")
        self.assertIn("Only 0 of", ctx.exception.reason)

    def test_newest_version(self):
        self.assertEqual(newest([("b", "2026-01-01"), ("a", "2026-02-01")]).version, "a")    # date first
        self.assertEqual(newest([("lqm-1", "2026-01-01"), ("lqm-2", "2026-01-01")]).version, "lqm-2")  # then name
        src = FakeSource({"zz-old": [{"scored_at": "2025-12-01"}], "aa-new": [{"scored_at": "2026-01-02"}]})
        self.assertEqual(src.latest_version(5).version, "aa-new")

    def test_file_source_versions_and_missing_file(self):
        path = Path(TMP.name) / "two.csv"
        fixture.write(fixture.small(FULL_ROWS, 300), path)
        fixture.write(versioned(fixture.small(FULL_ROWS, 300), "FIXTURE-2", "2026-02-01T00:00:00"), path, append=True)
        src = FileSource(path)
        self.assertEqual(src.latest_version(5).version, "FIXTURE-2")
        rows = src.fetch("FIXTURE-synthetic-1", 5)
        self.assertTrue(rows and all(r["model_version"] == "FIXTURE-synthetic-1" for r in rows))
        self.assertTrue(any(r["value_gap_pct"] == "Infinity" for r in rows) and any(r["value_gap_pct"] == "NaN" for r in rows))
        with self.assertRaises(SourceError) as ctx:
            FileSource(Path(TMP.name) / "missing.csv").latest_version(5)
        self.assertEqual(ctx.exception.category, "unreachable")

    def test_fixture_has_every_case(self):
        small = fixture.small(FULL_ROWS, 1500)
        for rows in (FULL_ROWS, small):
            self.assertTrue(any(not r["_has_club"] for r in rows))
            self.assertTrue(all(r["model_value_eur"] is None for r in rows if not r["_has_club"]))   # as in the live table
            m0 = [r for r in rows if r["market_value_eur"] == 0 and r["_has_club"]]
            self.assertTrue(any(math.isinf(r["value_gap_pct"]) for r in m0) and any(math.isnan(r["value_gap_pct"]) for r in m0))
            self.assertEqual({r["cluster_id"] for r in rows}, {-1, 0, 1, 2, 3})
            self.assertTrue(all(r["is_goalkeeper"] for r in rows if r["cluster_id"] == -1))
        self.assertEqual(len(FULL_ROWS), 18944)

    def test_clean(self):
        self.assertEqual(clean({"a": [1.0, float("nan"), {"b": float("inf")}], "c": "x"}), {"a": [1.0, None, {"b": None}], "c": "x"})


class Security(unittest.TestCase):
    def test_table_name_pattern_is_refused_before_connecting(self):
        fc = FakeConnector()
        for bad in ("scores; DROP TABLE x", "a.b.c.d", "sco-res", "`x`", ""):
            src = DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, table=bad or " ", connect=fc)
            with self.assertRaises(SourceError) as ctx:
                src.latest_version(5)
            self.assertEqual(ctx.exception.category, "not_configured")
        self.assertEqual(fc.calls, [])
        self.assertEqual(DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, table="main.ml.recruitment_scores",
                                          connect=fc).quoted_table(), "`main`.`ml`.`recruitment_scores`")

    def test_runs_without_the_connector_and_without_variables(self):
        self.assertNotIn("databricks", sys.modules)
        with self.assertRaises(SourceError) as ctx:
            DatabricksSource.from_env({}).latest_version(5)
        self.assertEqual((ctx.exception.category, ctx.exception.missing),
                         ("not_configured", ["DATABRICKS_HOST", "DATABRICKS_HTTP_PATH", "DATABRICKS_TOKEN"]))
        env = {"DATABRICKS_HOST": SECRET_HOST, "DATABRICKS_HTTP_PATH": SECRET_PATH, "DATABRICKS_TOKEN": SECRET_TOKEN}
        try:
            import databricks.sql  # noqa: F401
            installed = True
        except ImportError:
            installed = False
        if not installed:
            with self.assertRaises(SourceError) as ctx:
                DatabricksSource.from_env(env).latest_version(5)
            self.assertEqual(ctx.exception.missing, ["databricks-sql-connector"])
        self.assertNotIn(SECRET_TOKEN, repr(DatabricksSource.from_env(env)))
        self.assertEqual(mask_host(SECRET_HOST), "dbc-****.cloud.databricks.com")
        self.assertEqual(mask_host("https://adb-1234567890.7.azuredatabricks.net/"), "adb-****.7.azuredatabricks.net")

    def test_parameters_not_string_formatting(self):
        rows = versioned(fixture.small(FULL_ROWS, 50), "lqm-rf-1", "2026-11-13")
        fc = FakeConnector(rows=rows)
        src = DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, connect=fc)
        info = src.latest_version(5)
        got = src.fetch(info.version, 5)
        self.assertEqual(len(got), len(rows))
        statement, params = fc.statements[-1]
        self.assertEqual(statement, "SELECT * FROM `recruitment_scores` WHERE model_version = ?")
        self.assertEqual(params, ["lqm-rf-1"])
        self.assertNotIn("lqm-rf-1", statement)
        self.assertTrue(all(c["use_cloud_fetch"] is False and c["access_token"] == SECRET_TOKEN for c in fc.calls))

    def test_connector_value_types(self):
        """DECIMAL columns arrive as Decimal, DATE/TIMESTAMP as date/datetime, BOOLEAN as bool."""
        import datetime
        from decimal import Decimal
        rows = []
        for r in versioned(fixture.small(FULL_ROWS, 400), "lqm-rf-2", datetime.date(2026, 11, 13)):
            gap, model = r["value_gap_pct"], r["model_value_eur"]                # NULL arrives as None
            rows.append(dict(r, market_value_eur=Decimal(r["market_value_eur"]),
                             model_value_eur=None if model is None else Decimal(model),
                             value_gap_pct=gap if gap is None or not math.isfinite(gap) else Decimal(str(gap)),
                             is_goalkeeper=bool(r["is_goalkeeper"]), is_anomaly=False))
        fc = FakeConnector(rows=rows, version="lqm-rf-2", scored_at=datetime.datetime(2026, 11, 13, 14, 17))
        src = DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, connect=fc)
        info = src.latest_version(5)
        self.assertEqual((info.version, info.scored_at), ("lqm-rf-2", "2026-11-13T14:17:00"))
        out = sync.normalize(src.fetch(info.version, 5))
        scored = [r for r in out if r["model"] is not None]
        self.assertTrue(scored and all(isinstance(r["model"], float) and r["model"] > 0 for r in scored))
        no_club = {r["sofifa_id"] for r in rows if not r["_has_club"]}
        self.assertEqual({r["sofifa_id"] for r in out if r["model"] is None}, no_club)   # NULL model: no club only
        self.assertEqual(sum(r["is_goalkeeper"] for r in out), sum(1 for r in rows if r["is_goalkeeper"]))
        self.assertTrue(any(r["market"] == 0.0 for r in out))

    def test_error_categories(self):
        for mode, category in (("auth", "auth_failed"), ("dns", "unreachable"), ("missing_table", "table_not_found")):
            src = DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, connect=FakeConnector(mode))
            with self.assertRaises(SourceError) as ctx:
                src.latest_version(5)
            e = ctx.exception
            self.assertEqual(e.category, category, mode)
            for secret in (SECRET_TOKEN, SECRET_HOST, SECRET_PATH, "f00dfeedbeef1234"):
                self.assertNotIn(secret, e.message)
                self.assertNotIn(secret, e.detail or "")


# =============================================================================== with a database
class WithDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # v6-C8: cls.db is the recruitment service's database (scores, syncs, shortlist); the web app's (accounts,
        # squads, players) is cls.web_db. cls.app is the web app, which forwards /api/recruitment/* to cls.rapp.
        cls.tmp = tempfile.TemporaryDirectory()
        cls.web_db = Path(cls.tmp.name) / "t.db"
        cls.db = Path(cls.tmp.name) / "recruitment.db"
        seed_database(config.PLAYERS_CSV, cls.web_db)
        service_pair.register(cls.db, cls.web_db)
        cls.box = {"src": FakeSource({"FIXTURE-synthetic-1": FULL_ROWS})}
        cls.app = create_app(db_path=cls.db, auto_seed=False, recruitment_source=lambda: cls.box["src"])
        cls.rapp = cls.app.recruitment_app

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def conn(self):
        return store_conn(self.db)

    def svc(self, conn):
        return RecruitmentService(conn, self.db, self.rapp.extensions["recruitment"],
                                  self.rapp.extensions["recruitment_webapp"])

    def sync_now(self, src=None):
        """Run one sync in the foreground with `src` (default: the current source)."""
        src = src or self.box["src"]
        conn = self.conn()
        try:
            job_id, created = store.start_job(conn, None, src.kind)
            self.assertTrue(created)
            return sync.run(self.db, job_id, src, 10)
        finally:
            conn.close()

    def snapshot(self):
        conn = self.conn()
        try:
            rows = conn.execute("SELECT * FROM recruitment_scores ORDER BY player_id").fetchall()
            cur = store.current_version(conn)
            return [tuple(r) for r in rows], (cur["version"] if cur else None)
        finally:
            conn.close()

    def client(self, name):
        c = self.app.test_client()
        c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
        return c


def store_conn(db):
    from recruitment.db import connect                            # v6-C8: recruitment.db
    return connect(db)


class Sync(WithDb):
    def test_full_fixture_sync_counts_timing_and_idempotency(self):
        csv_path = fixture.write(FULL_ROWS, Path(self.tmp.name) / "recruitment_scores_FIXTURE_full.csv")
        t = time.perf_counter()
        job = self.sync_now(FileSource(csv_path))               # read and parse the CSV, validate, match, save
        took = time.perf_counter() - t
        self.assertEqual(job["status"], "done", job)
        c = job["summary"]
        self.assertEqual((c["rows_read"], c["matched"], c["skipped_no_app_player"], c["no_market_price"], c["anomalies"],
                          c["without_score"]), (18944, 18719, 225, 12, 0, 0))
        self.assertLess(c["gap_check_max_diff"], 0.01)
        print(f"\n[timing] full-size fixture sync from the CSV file (18,944 rows): {took:.2f} s")
        first = self.snapshot()
        again = self.sync_now(FakeSource({"FIXTURE-synthetic-1": FULL_ROWS}))
        self.assertEqual(again["status"], "done")
        self.assertEqual(self.snapshot(), first)                                   # same version twice: same state

    def test_refused_and_failed_syncs_change_nothing(self):
        self.sync_now(FakeSource({"FIXTURE-synthetic-1": FULL_ROWS}))
        before = self.snapshot()
        truncated = versioned(FULL_ROWS[:5000], "FIXTURE-truncated", "2026-03-01T00:00:00")
        job = self.sync_now(FakeSource({"FIXTURE-truncated": truncated}))
        self.assertEqual((job["status"], job["error_category"]), ("refused", "refused"))
        self.assertIn("at least 90%", job["error_message"])
        self.assertEqual(self.snapshot(), before)
        job = self.sync_now(FakeSource({"x": FULL_ROWS}, error="unreachable"))
        self.assertEqual((job["status"], job["error_category"]), ("failed", "unreachable"))
        self.assertEqual(self.snapshot(), before)
        original = store._insert_scores

        def explode(conn, scores):                     # fail after the DELETE, inside the transaction
            original(conn, scores[:10])
            raise RuntimeError("disk full")
        store._insert_scores = explode
        try:
            job = self.sync_now(FakeSource({"FIXTURE-synthetic-2": versioned(FULL_ROWS, "FIXTURE-synthetic-2", "2026-02-01")}))
        finally:
            store._insert_scores = original
        self.assertEqual((job["status"], job["error_category"]), ("failed", "error"))
        self.assertEqual(self.snapshot(), before)

    def test_ten_simultaneous_starts_create_one_job(self):
        self.box["src"] = FakeSource({"FIXTURE-synthetic-1": FULL_ROWS}, delay=0.8)
        c = self.client("rcrace")
        session = c.get_cookie("session").value
        codes, ids = [], []

        def go():
            other = self.app.test_client()
            other.set_cookie("session", session)
            r = other.post("/api/recruitment/sync", json={})
            codes.append(r.status_code)
            ids.append(r.get_json()["sync"]["id"])
        conn = self.conn()
        before = conn.execute("SELECT COUNT(*) FROM recruitment_syncs").fetchone()[0]
        threads = [threading.Thread(target=go) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertNotIn(500, codes)
        self.assertEqual(len(set(ids)), 1)
        for _ in range(100):
            job = store.job(conn)
            if job["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(job["status"], "done")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM recruitment_syncs").fetchone()[0], before + 1)
        conn.close()
        self.box["src"] = FakeSource({"FIXTURE-synthetic-1": FULL_ROWS})


class Status(WithDb):
    def test_every_remote_state(self):
        for category in STATES[1:]:
            rt = Runtime(lambda c=category: FakeSource({"v": [{"scored_at": "x"}]}, error=c))
            self.assertEqual(rt.remote_status()["state"], category)
        rt = Runtime(lambda: FakeSource({"v": [{"scored_at": "x"}]}, delay=1.0), status_timeout=0.2)
        self.assertEqual(rt.remote_status()["state"], "timeout")
        ok = Runtime(lambda: FakeSource({"v9": [{"scored_at": "2026-01-01"}]})).remote_status()
        self.assertEqual((ok["state"], ok["version"]), ("ok", "v9"))

    def test_cache_and_check_now(self):
        clock = [1000.0]
        src = FakeSource({"v1": [{"scored_at": "2026-01-01"}]})
        rt = Runtime(lambda: src, clock=lambda: clock[0])
        rt.remote_status()
        self.assertTrue(rt.remote_status()["cached"])
        self.assertEqual(src.calls["latest"], 1)
        clock[0] += STATUS_CACHE_S + 1
        self.assertFalse(rt.remote_status()["cached"])
        self.assertEqual(src.calls["latest"], 2)
        rt.remote_status(force=True)                                    # "Check now" bypasses the cache
        self.assertEqual(src.calls["latest"], 3)
        again = rt.remote_status(force=True)                            # ... at most once every 15 s
        self.assertEqual(src.calls["latest"], 3)
        self.assertGreater(again["retry_after_s"], 0)
        clock[0] += CHECK_NOW_MIN_INTERVAL_S + 1
        rt.remote_status(force=True)
        self.assertEqual(src.calls["latest"], 4)

    def test_update_available_and_refused(self):
        self.sync_now(FakeSource({"FIXTURE-synthetic-1": FULL_ROWS}))
        conn = self.conn()
        try:
            self.box["src"] = FakeSource({"FIXTURE-synthetic-1": FULL_ROWS})
            self.assertFalse(self.svc(conn).status()["update_available"])
            newer = versioned(FULL_ROWS[:3000], "FIXTURE-cut", "2026-05-01T00:00:00")
            self.box["src"] = FakeSource({"FIXTURE-synthetic-1": FULL_ROWS, "FIXTURE-cut": newer})
            st = self.svc(conn).status()
            self.assertTrue(st["update_available"])
            self.assertEqual(st["remote"]["version"], "FIXTURE-cut")
            self.assertIsNone(st["update_refused"])
            self.sync_now()
            st = self.svc(conn).status()
            self.assertEqual(st["update_refused"]["version"], "FIXTURE-cut")
            self.assertEqual(st["local"]["version"], "FIXTURE-synthetic-1")              # the old copy stays
        finally:
            conn.close()
            self.box["src"] = FakeSource({"FIXTURE-synthetic-1": FULL_ROWS})


class SecretsEndToEnd(WithDb):
    def test_no_secret_in_responses_logs_or_rows(self):
        records = []
        handler = logging.Handler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))   # includes any traceback
        handler.emit = lambda r: records.append(handler.format(r))
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        texts = []
        try:
            c = self.client("rcsecret")
            for mode in ("auth", "dns", "missing_table"):
                self.box["src"] = DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, connect=FakeConnector(mode))
                r = c.get("/api/recruitment/status?force=1")
                texts.append(r.get_data(as_text=True))
                self.assertIn("dbc-****.cloud.databricks.com", texts[-1])
                self.sync_now()
            good = versioned(FULL_ROWS, "lqm-rf-1", "2026-11-13")
            self.box["src"] = DatabricksSource(SECRET_HOST, SECRET_PATH, SECRET_TOKEN, connect=FakeConnector("ok", good))
            self.assertEqual(self.sync_now()["status"], "done")
            for path in ("/api/recruitment/status?force=1", "/api/recruitment/sync", "/api/recruitment/players?preset=all"):
                texts.append(c.get(path).get_data(as_text=True))
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
            self.box["src"] = FakeSource({"FIXTURE-synthetic-1": FULL_ROWS})
        conn = self.conn()
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            for row in conn.execute(f"SELECT * FROM {table}"):
                texts.extend(str(v) for v in row if isinstance(v, str))
        conn.close()
        texts.extend(str(r) for r in records)
        blob = "\n".join(texts)
        for secret in (SECRET_TOKEN, SECRET_HOST, SECRET_PATH, "f00dfeedbeef1234", "12ab34cd"):
            self.assertNotIn(secret, blob, secret)
        self.assertTrue(any("auth_failed" in str(r) for r in records))


class Api(WithDb):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        conn = store_conn(cls.db)
        job_id, _ = store.start_job(conn, None, "fake")
        conn.close()
        sync.run(cls.db, job_id, FakeSource({"FIXTURE-synthetic-1": FULL_ROWS}), 10)

    def get(self, c, path):
        r = c.get(path)
        self.assertEqual(r.status_code, 200, (path, r.get_data(as_text=True)[:200]))
        data = strict(r.data)
        for key in ("model_version", "scored_at", "source", "label"):
            self.assertIn(key, data["meta"])
        self.assertEqual(data["meta"]["label"], "cross-validated model estimate")
        return data

    def test_signed_out_and_json_rules(self):
        anon = self.app.test_client()
        for path in ("/api/recruitment/status", "/api/recruitment/sync", "/api/recruitment/players"):
            self.assertEqual(anon.get(path).status_code, 401)
        self.assertEqual(anon.post("/api/recruitment/sync", json={}).status_code, 401)
        c = self.client("rcjson")
        not_json = c.post("/api/recruitment/sync", data="x")
        self.assertEqual(not_json.status_code, 415)
        self.assertIn("meta", strict(not_json.data))
        started = c.post("/api/recruitment/sync", json={})
        self.assertIn(started.status_code, (200, 202))
        self.assertEqual(strict(started.data)["meta"]["label"], "cross-validated model estimate")
        for _ in range(100):
            if c.get("/api/recruitment/sync").get_json()["sync"]["status"] != "running":
                break
            time.sleep(0.1)
        for path in ("/api/recruitment/status", "/api/recruitment/sync", "/api/recruitment/players",
                     "/api/recruitment/players?preset=all&sort=market&order=asc"):
            self.get(c, path)
        bad = c.get("/api/recruitment/players?sort=bogus")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("meta", strict(bad.data))

    def test_nan_never_reaches_json(self):
        c = self.client("rcnan")
        original = RecruitmentService.sync_view
        RecruitmentService.sync_view = lambda self: {"sync": None, "value": float("nan"), "big": [float("inf")]}
        try:
            data = self.get(c, "/api/recruitment/sync")
        finally:
            RecruitmentService.sync_view = original
        self.assertEqual((data["value"], data["big"]), (None, [None]))

    def test_list_filters_presets_paging_sorting(self):
        c = self.client("rclist")
        t = time.perf_counter()
        young = self.get(c, "/api/recruitment/players?preset=young")
        print(f"\n[timing] filtered list request (Young talents): {(time.perf_counter() - t) * 1000:.0f} ms")
        self.assertEqual(young["filters"]["max_price_note"], "budget")
        self.assertEqual(young["filters"]["max_price"], 100.0)
        self.assertTrue(young["rows"])
        gaps = [r["gap_pct"] for r in young["rows"]]
        self.assertEqual(gaps, sorted(gaps, reverse=True))
        self.assertTrue(all(r["age"] < 25 and r["market_value_eur"] > 2_000_000 and r["gap_pct"] > 0 for r in young["rows"]))
        conn = self.conn()
        expected = conn.execute("SELECT COUNT(*) FROM recruitment_scores s JOIN players p ON p.id = s.player_id WHERE "
                                "p.age < 25 AND s.market_value_eur > 2000000 AND s.gap_pct > 0").fetchone()[0]
        conn.close()
        self.assertEqual(young["total"], expected)
        allp = self.get(c, "/api/recruitment/players?preset=all")
        self.assertEqual(allp["total"], 18719)
        last = self.get(c, f"/api/recruitment/players?preset=all&page={allp['pages']}")
        tail = [r["no_market_price"] for r in last["rows"]]
        self.assertTrue(tail[-1] and tail == sorted(tail))                         # no market price: listed last
        asc = self.get(c, f"/api/recruitment/players?preset=all&order=asc&page={allp['pages']}")
        self.assertTrue(asc["rows"][-1]["no_market_price"])                         # ... in either order
        p1 = self.get(c, "/api/recruitment/players?preset=all&sort=market&order=asc")
        p2 = self.get(c, "/api/recruitment/players?preset=all&sort=market&order=asc&page=2")
        values = [r["market_value_eur"] for r in p1["rows"] + p2["rows"]]
        self.assertEqual(values, sorted(values))
        self.assertFalse({r["player_id"] for r in p1["rows"]} & {r["player_id"] for r in p2["rows"]})
        checks = {
            "role=Defender": lambda r: r["role"] == "Defender",
            "max_price=5": lambda r: r["squad_price"] <= 5.0,
            "min_age=30&max_age=31": lambda r: 30 <= r["age"] <= 31,
            "cluster=3": lambda r: r["cluster_id"] == 3,
            "cluster=-1": lambda r: r["cluster_name"] == "Unclustered",
            "min_market=50000000": lambda r: r["market_value_eur"] > 50_000_000,
            "positive_gap=1": lambda r: r["gap_pct"] > 0,
            "q=messi": lambda r: "messi" in r["name"].lower(),
        }
        for q, ok in checks.items():
            data = self.get(c, f"/api/recruitment/players?preset=all&{q}")
            self.assertTrue(0 < data["total"] < 18719, q)
            self.assertTrue(all(ok(r) for r in data["rows"]), q)
        for q in ("role=Coach", "min_age=abc", "order=sideways", "preset=cheap", "page=0"):
            self.assertEqual(c.get(f"/api/recruitment/players?{q}").status_code, 400, q)
        no_limit = self.get(c, "/api/recruitment/players?preset=young&max_price=")
        self.assertIsNone(no_limit["filters"]["max_price"])

    def test_complete_squad_keeps_the_budget_default(self):
        from tests.test_championships import coach
        c = coach(self.app, "rcfull")
        data = self.get(c, "/api/recruitment/players?preset=young")
        self.assertEqual(data["squad_complete"], True)
        self.assertEqual((data["filters"]["max_price_note"], data["filters"]["max_price"]), ("complete", data["budget_left"]))
        self.assertTrue(all(r["squad_price"] <= data["budget_left"] + 1e-9 for r in data["rows"]))

    def test_start_up_and_the_list_make_no_remote_call(self):
        calls = {"factory": 0}
        src = FakeSource({"FIXTURE-synthetic-1": [{"scored_at": "2026-01-15T09:00:00"}]})

        def factory():
            calls["factory"] += 1
            return src
        app = create_app(db_path=self.db, auto_seed=False, recruitment_source=factory)
        self.assertEqual((calls["factory"], src.calls["latest"], src.calls["fetch"]), (0, 0, 0))   # start-up
        c = app.test_client()
        c.post("/api/auth/register", json={"username": "rcnonet", "password": "secret1", "club_name": "No Net FC"})
        for path in ("/api/recruitment/players", "/api/recruitment/players?preset=all&page=3", "/api/recruitment/sync"):
            self.assertEqual(c.get(path).status_code, 200)
        self.assertEqual((calls["factory"], src.calls["latest"], src.calls["fetch"]), (0, 0, 0))   # the list: local only
        self.assertEqual(c.get("/api/recruitment/status").get_json()["remote"]["state"], "ok")
        self.assertEqual(src.calls["latest"], 1)                                                 # only the status check


if __name__ == "__main__":
    unittest.main()
