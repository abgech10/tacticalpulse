"""The recruitment service on its own (v6-C8): signed requests only, its own database, the web app's part over HTTP
(here a stand-in, recruitment/tests/fake_webapp.py), the one-time copy, and the service being independent of the web
app's code. Run from the tfa_website folder:  python -m unittest discover -s recruitment/tests -t ."""
import ast
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from recruitment import config, store, sync
from recruitment.app import create_app
from recruitment.db import LEGACY_TABLES, connect
from recruitment.errors import Unavailable
from recruitment.source import FakeSource
from recruitment.tests.fake_webapp import FakeWebApp, Transport, score_rows
from shared import signing

SECRET = b"recruitment-suite-secret-0123456789"
PACKAGE = Path(__file__).resolve().parents[1]


class Service(unittest.TestCase):
    """The service with a made-up catalogue of 40 players, every one scored (version FAKE-1)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "recruitment.db"
        self.web = FakeWebApp(SECRET)
        self.to_web = Transport(self.web.app)
        self.src = FakeSource({"FAKE-1": score_rows(self.web.players)})
        self.app = create_app(db_path=self.db, recruitment_source=lambda: self.src, webapp_transport=self.to_web,
                              internal_secret=SECRET, main_url="http://main.test", background=False)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def sync_now(self):
        self.app.extensions["recruitment_bootstrap"].ensure()
        conn = connect(self.db)
        try:
            job_id, _ = store.start_job(conn, None, self.src.kind)
        finally:
            conn.close()
        return sync.run(self.db, job_id, self.src, 10)

    def call(self, method, path, user="7", body=None, secret=SECRET, headers=None):
        raw = b"" if body is None else json.dumps(body).encode()
        signed = {} if user is None else signing.sign(secret, user, method, path, raw)
        if body is not None:
            signed["Content-Type"] = "application/json"
        return self.client.open(path, method=method, data=raw or None, headers={**signed, **(headers or {})})


class SignedRequestsOnly(Service):
    def test_missing_wrong_old_or_service_signatures_are_refused(self):
        self.assertEqual(self.call("GET", "/api/recruitment/players", user=None).status_code, 401)
        self.assertEqual(self.call("GET", "/api/recruitment/players", secret=b"another-secret-0123456789").status_code, 401)
        self.assertEqual(self.call("GET", "/api/recruitment/players", user="service").status_code, 401)
        old = signing.sign(SECRET, "7", "GET", "/api/recruitment/players", now=time.time() - signing.MAX_SKEW_S - 5)
        self.assertEqual(self.client.get("/api/recruitment/players", headers=old).status_code, 401)
        r = self.call("GET", "/api/recruitment/players", user=None)
        self.assertEqual(r.get_json(), {"error": "Missing or wrong signature"})        # no meta, nothing else
        self.assertEqual(self.web.calls, [])                                           # the web app was not asked

    def test_a_correct_signature_is_served_and_json_rules_hold(self):
        self.sync_now()
        r = self.call("GET", "/api/recruitment/players?preset=all")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["total"], 40)
        self.assertEqual(r.get_json()["meta"]["label"], "cross-validated model estimate")
        self.assertEqual(r.headers["X-TFA-Build"], config.BUILD)
        signed = signing.sign(SECRET, "7", "POST", "/api/recruitment/shortlist", b"x")
        not_json = self.client.post("/api/recruitment/shortlist", data=b"x", headers=signed)
        self.assertEqual(not_json.status_code, 415)
        self.assertIn("meta", not_json.get_json())

    def test_public_build_and_health(self):
        self.assertEqual(self.client.get("/api/meta").get_json(), {"service": "recruitment", "build": "v6-C8",
                                                                   "schema_version": 1})
        self.assertEqual(self.client.get("/healthz").get_json()["ok"], True)
        r = self.call("GET", "/api/recruitment/meta")
        self.assertEqual((r.get_json()["service"], r.get_json()["build"]), ("recruitment", "v6-C8"))


class WebAppPart(Service):
    def test_card_shortlist_and_list_use_the_web_apps_squad(self):
        self.sync_now()
        card = self.call("GET", "/api/recruitment/players/5").get_json()
        self.assertEqual((card["fit"], card["budget_left"]), ({"ok": True, "code": None, "reason": None}, 100.0))
        self.assertEqual(self.web.calls[-1][:2], ("GET", "/internal/squad"))
        self.assertEqual(self.call("POST", "/api/recruitment/shortlist", body={"player_id": 5, "note": "fast"}).status_code, 201)
        self.web.squads[7] = [5]
        items = self.call("GET", "/api/recruitment/shortlist").get_json()["items"]
        self.assertEqual([(i["player_id"], i["in_squad"], i["note"]) for i in items], [(5, True, "fast")])
        self.web.budget[7] = 3.0
        listed = self.call("GET", "/api/recruitment/players?preset=all").get_json()
        self.assertEqual((listed["budget_left"], listed["filters"]["max_price"]), (3.0, 3.0))
        self.assertEqual(listed["total"], 0)                                          # nobody costs 3.0M or less here
        other = self.call("GET", "/api/recruitment/shortlist", user="8").get_json()
        self.assertEqual(other["items"], [])                                           # one coach's list only

    def test_sign_asks_the_web_app_and_passes_its_answer_on(self):
        self.sync_now()
        r = self.call("POST", "/api/recruitment/sign", body={"player_id": 5})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.web.squads[7], [5])
        self.assertEqual(self.web.calls[-1][:3], ("POST", "/internal/squad/buy", "7"))
        again = self.call("POST", "/api/recruitment/sign", body={"player_id": 5})
        self.assertEqual((again.status_code, again.get_json()["error"]), (409, "Player 05 is already in your squad"))
        missing = self.call("POST", "/api/recruitment/sign", body={"player_id": 999})
        self.assertEqual((missing.status_code, missing.get_json()["error"]), (404, "Player not found"))
        conn = sqlite3.connect(self.db)
        tables = {t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.close()
        self.assertFalse(tables & {"users", "squad_players"})                         # no squad is kept here

    def test_web_app_down_reads_as_unavailable(self):
        self.sync_now()
        self.to_web.down = True
        r = self.call("GET", "/api/recruitment/players?preset=all")
        self.assertEqual(r.status_code, 503)
        self.assertEqual((r.get_json()["error"], r.get_json()["unavailable"]), ("Recruitment is temporarily unavailable", True))
        self.assertEqual(self.call("POST", "/api/recruitment/sign", body={"player_id": 5}).status_code, 503)
        self.to_web.down = False
        self.assertEqual(self.call("GET", "/api/recruitment/players?preset=all").status_code, 200)

    def test_a_secret_that_differs_from_the_web_apps_reads_as_unavailable(self):
        self.web.secret = b"the-web-apps-other-secret-0123"
        with self.assertLogs("tfa.recruitment.webapp", "ERROR") as logs:
            r = self.call("GET", "/api/recruitment/players?preset=all")
        self.assertEqual(r.status_code, 503)
        self.assertIn("TFA_INTERNAL_SECRET", "\n".join(logs.output))


class StartUpWork(Service):
    def test_the_catalogue_is_copied_and_follows_the_fingerprint(self):
        boot = self.app.extensions["recruitment_bootstrap"]
        boot.ensure()
        conn = connect(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM players").fetchone()[0], 40)
        conn.close()
        self.web.players[0][2] = "Renamed Player"
        fresh = self.web.catalogue_payload()["fingerprint"]
        self.sync_now()
        r = self.call("GET", "/api/recruitment/players/1", headers={"X-TFA-Catalogue": fresh})
        self.assertEqual(r.get_json()["player"]["name"], "Renamed Player")
        before = len(self.web.calls)
        self.call("GET", "/api/recruitment/players/1", headers={"X-TFA-Catalogue": fresh})
        self.assertFalse(any(path == "/internal/catalogue" for _m, path, _u in self.web.calls[before:]))   # once

    def test_the_one_time_copy_keeps_every_row_and_is_all_or_nothing(self):
        columns = {t: list(c) for t, c in LEGACY_TABLES.items()}
        shortlist = [(i, (i, 3, i, f"note {i}", "2026-11-01 10:00:00", "FAKE-0")) for i in range(1, 6)]
        scores = [(p[0], (p[0], p[7], 1e6, 2e6, 100.0, 100.0, 1, "Cluster 1", 0, 0, "MID", "FAKE-0"))
                  for p in self.web.players]
        versions = [(1, ("FAKE-0", "2025-12-01", "file", "2025-12-02 09:00:00", "{}", 20.0, 40.0, 80, 1))]
        syncs = [(1, (1, None, "file", "FAKE-0", "2025-12-01", "done", "done", 1.0, 40, None, None, "{}", 1.5,
                      "2025-12-02 09:00:00", "2025-12-02 09:00:02"))]
        self.web.export = {"recruitment_shortlist": {"columns": columns["recruitment_shortlist"], "rows": shortlist},
                           "recruitment_scores": {"columns": columns["recruitment_scores"], "rows": scores},
                           "recruitment_versions": {"columns": columns["recruitment_versions"], "rows": versions},
                           "recruitment_syncs": {"columns": columns["recruitment_syncs"], "rows": syncs}}
        boot = self.app.extensions["recruitment_bootstrap"]
        real = self.to_web.__call__
        seen = {"n": 0}

        def flaky(method, url, headers, body, timeout):
            if "/internal/recruitment/export" in url:
                seen["n"] += 1
                if seen["n"] == 3:
                    raise TimeoutError("timed out")
            return real(method, url, headers, body, timeout)
        self.app.extensions["recruitment_webapp"].transport = flaky
        with self.assertRaises(Unavailable):
            boot.ensure()
        conn = connect(self.db)
        self.assertEqual([conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in LEGACY_TABLES], [0, 0, 0, 0])
        conn.close()
        self.app.extensions["recruitment_webapp"].transport = real
        boot.ensure()
        conn = connect(self.db)
        for table, rows in (("recruitment_shortlist", shortlist), ("recruitment_scores", scores),
                            ("recruitment_versions", versions), ("recruitment_syncs", syncs)):
            got = [tuple(r) for r in conn.execute(f"SELECT {', '.join(LEGACY_TABLES[table])} FROM {table} ORDER BY rowid")]
            self.assertEqual(got, [v for _i, v in rows], table)
        record = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'legacy_copy'").fetchone()[0])
        conn.close()
        self.assertEqual(record["rows"], {"recruitment_versions": 1, "recruitment_scores": 40, "recruitment_syncs": 1,
                                          "recruitment_shortlist": 5})
        notes = self.call("GET", "/api/recruitment/shortlist", user="3").get_json()["items"]
        self.assertEqual(sorted(i["note"] for i in notes), [f"note {i}" for i in range(1, 6)])

    def test_a_missing_table_in_football_db_is_not_an_error(self):
        self.app.extensions["recruitment_bootstrap"].ensure()
        conn = connect(self.db)
        record = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'legacy_copy'").fetchone()[0])
        conn.close()
        self.assertTrue(record["copied"])
        self.assertEqual(sorted(record["missing_in_football_db"]), sorted(LEGACY_TABLES))


class Signing(unittest.TestCase):
    """The shared helper, as this service uses it (the web app's suite tests it too)."""

    def test_correct_is_accepted_wrong_or_missing_is_refused(self):
        h = signing.sign(SECRET, "12", "GET", "/api/recruitment/players?preset=young", b"")
        self.assertEqual(signing.verify(SECRET, h, "GET", "/api/recruitment/players?preset=young", b""), "12")
        self.assertIsNone(signing.verify(SECRET, {}, "GET", "/api/recruitment/players?preset=young", b""))
        self.assertIsNone(signing.verify(SECRET, h, "GET", "/api/recruitment/players?preset=all", b""))
        self.assertIsNone(signing.verify(b"wrong-secret-0123456789", h, "GET", "/api/recruitment/players?preset=young", b""))
        self.assertIsNone(signing.verify(SECRET, {**h, signing.USER_HEADER: "13"}, "GET",
                                         "/api/recruitment/players?preset=young", b""))
        self.assertIsNone(signing.verify(None, h, "GET", "/api/recruitment/players?preset=young", b""))


class Independence(unittest.TestCase):
    def test_the_service_imports_nothing_from_the_web_app(self):
        for path in PACKAGE.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module and node.level == 0 else [])
                for name in names:
                    self.assertNotIn(name.split(".")[0], ("backend", "tests"), f"{path.name} imports {name}")

    def test_the_build_is_kept_in_one_place(self):
        self.assertEqual(config.BUILD, "v6-C8")


if __name__ == "__main__":
    unittest.main()
