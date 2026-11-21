"""v6-C8: Recruitment as its own service behind the web app, each with its own database.

Signing, the web app's gateway and internal endpoints, the same answers as the v6-C7d monolith, the site when the
recruitment service is down, signing a player through squad_service.buy(), the one-time copy from football.db, the
catalogue copy, the builds, and the rules of the split (imports, databases, secrets, Docker files)."""
import ast
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import config
from backend.db.seed_from_csv import seed_database
from backend.main import create_app as create_web_app
from backend.services import squad_service
from recruitment import config as rconfig
from recruitment import store, sync
from recruitment.db import LEGACY_TABLES
from recruitment.db import connect as rconnect
from recruitment.errors import Unavailable
from recruitment.source import FakeSource
from shared import signing
from tests import service_pair
from tests import test_recruitment as base
from tests.test_championships import coach
from tests.test_recruitment_6b import Db as RecruitmentDb

ROOT = Path(__file__).resolve().parents[1]
STORED = ROOT / "tests" / "fixtures" / "recruitment_v6C7d_results.json"
UNAVAILABLE = {"error": "Recruitment is temporarily unavailable", "unavailable": True}


def setUpModule():
    base.setUpModule()                       # the full-size synthetic score fixture (base.FULL_ROWS), built once


def tearDownModule():
    base.tearDownModule()


def scrub(value, volatile):
    if isinstance(value, dict):
        return {k: scrub(v, volatile) for k, v in value.items() if k not in volatile}
    if isinstance(value, list):
        return [scrub(v, volatile) for v in value]
    return value


def status_of(client, path):
    r = client.get(path)
    r.close()                                   # a page is a file: close it (no ResourceWarning)
    return r.status_code


def sync_full(rdb, src):
    conn = rconnect(rdb)
    try:
        job_id, created = store.start_job(conn, None, src.kind)
        assert created
    finally:
        conn.close()
    return sync.run(rdb, job_id, src, 10)


# ================================================================================================ unit: the signature
class Signing(unittest.TestCase):
    SECRET = b"unit-test-secret-0123456789"
    NOW = 1_800_000_000

    def signed(self, user="42", method="POST", target="/api/recruitment/shortlist?x=1", body=b'{"player_id": 7}'):
        return signing.sign(self.SECRET, user, method, target, body, now=self.NOW)

    def check(self, headers, method="POST", target="/api/recruitment/shortlist?x=1", body=b'{"player_id": 7}',
              secret=SECRET, now=NOW + 5):
        return signing.verify(secret, headers, method, target, body, now=now)

    def test_a_correct_signature_is_accepted(self):
        self.assertEqual(self.check(self.signed()), "42")
        service = signing.sign(self.SECRET, "service", "GET", "/internal/catalogue", now=self.NOW)
        self.assertEqual(signing.verify(self.SECRET, service, "GET", "/internal/catalogue", b"", now=self.NOW), "service")
        self.assertEqual(self.check(self.signed(), now=self.NOW + signing.MAX_SKEW_S), "42")     # at the edge

    def test_a_wrong_or_missing_signature_is_refused(self):
        good = self.signed()
        cases = {
            "no headers": {},
            "no signature": {k: v for k, v in good.items() if k != signing.SIGNATURE_HEADER},
            "no user": {k: v for k, v in good.items() if k != signing.USER_HEADER},
            "no time": {k: v for k, v in good.items() if k != signing.TIME_HEADER},
            "another user": {**good, signing.USER_HEADER: "43"},
            "service instead of a user": {**good, signing.USER_HEADER: "service"},
            "one character changed": {**good, signing.SIGNATURE_HEADER: ("0" if good[signing.SIGNATURE_HEADER][0] != "0"
                                                                          else "1") + good[signing.SIGNATURE_HEADER][1:]},
            "not a number of seconds": {**good, signing.TIME_HEADER: "soon"},
            "a bad user id": {**good, signing.USER_HEADER: "-1"},
        }
        for name, headers in cases.items():
            self.assertIsNone(self.check(headers), name)
        self.assertIsNone(self.check(good, method="PUT"), "another method")
        self.assertIsNone(self.check(good, target="/api/recruitment/shortlist?x=2"), "another query")
        self.assertIsNone(self.check(good, target="/api/recruitment/sign?x=1"), "another path")
        self.assertIsNone(self.check(good, body=b'{"player_id": 8}'), "another body")
        self.assertIsNone(self.check(good, secret=b"another-secret-0123456789"), "another secret")
        self.assertIsNone(self.check(good, secret=None), "no secret configured")
        self.assertIsNone(self.check(good, now=self.NOW + signing.MAX_SKEW_S + 1), "too old (a replay)")
        self.assertIsNone(self.check(good, now=self.NOW - signing.MAX_SKEW_S - 1), "from the future")
        for bad_user in ("0", "abc", "1" * 13, ""):
            with self.assertRaises(ValueError, msg=bad_user):
                signing.sign(self.SECRET, bad_user, "GET", "/x")
        with self.assertRaises(ValueError):
            signing.sign(b"", "1", "GET", "/x")

    def test_the_secret_comes_from_the_environment_only(self):
        self.assertIsNone(signing.secret_from_env({}))
        self.assertIsNone(signing.secret_from_env({"TFA_INTERNAL_SECRET": "   "}))
        with self.assertLogs("tfa.signing", "WARNING") as logs:
            self.assertIsNone(signing.secret_from_env({"TFA_INTERNAL_SECRET": "short-one"}))   # under 16 characters
        self.assertNotIn("short-one", "\n".join(logs.output))                               # the value is never logged
        self.assertEqual(signing.secret_from_env({"TFA_INTERNAL_SECRET": " long-enough-secret-123 "}),
                         b"long-enough-secret-123")


# ================================================================================================ both services
class Split(RecruitmentDb):
    """The web app (self.app) and the recruitment service (self.rapp) in this process, the full fixture synced."""

    def rclient(self, user=None, method="GET", target="/api/recruitment/players", body=b"", secret=service_pair.SECRET):
        """Headers for a call straight to the recruitment service, signed for `user` (None: unsigned)."""
        if user is None:
            return {}
        return signing.sign(secret.encode(), str(user), method, target, body)


class Gateway(Split):
    def test_requests_are_forwarded_signed_and_without_the_cookie(self):
        c = self.fresh("c8gw")
        uid = self.user_id(c)
        before = len(self.app.to_recruitment.calls)
        self.get(c, "/api/recruitment/players?preset=young")
        method, path = self.app.to_recruitment.calls[before]
        headers = self.app.to_recruitment.headers[before]
        self.assertEqual((method, path), ("GET", "/api/recruitment/players?preset=young"))
        self.assertEqual(headers[signing.USER_HEADER], str(uid))
        self.assertEqual(signing.verify(service_pair.SECRET.encode(), headers, "GET",
                                        "/api/recruitment/players?preset=young", b""), str(uid))
        self.assertNotIn("Cookie", headers)
        self.assertFalse(any("session" in v for v in headers.values()))
        self.assertIn("X-TFA-Catalogue", headers)

    def test_signed_out_is_401_and_nothing_is_forwarded(self):
        anon = self.app.test_client()
        before = len(self.app.to_recruitment.calls)
        for method, path in (("get", "/api/recruitment/players"), ("post", "/api/recruitment/sign"),
                             ("get", "/api/recruitment/meta"), ("post", "/api/recruitment/shortlist")):
            r = getattr(anon, method)(path, json={})
            self.assertEqual((r.status_code, r.get_json()), (401, {"error": "Please sign in"}), path)
        self.assertEqual(len(self.app.to_recruitment.calls), before)

    def test_wrong_method_and_unknown_path_are_answered_by_the_web_app(self):
        c = self.fresh("c8routes")
        before = len(self.app.to_recruitment.calls)
        self.assertEqual(c.put("/api/recruitment/players", json={}).status_code, 405)
        self.assertEqual(c.post("/api/recruitment/status", json={}).status_code, 405)
        self.assertEqual(c.get("/api/recruitment/bogus").status_code, 404)
        self.assertEqual(c.get("/api/recruitment/players/abc").status_code, 404)
        self.assertEqual(len(self.app.to_recruitment.calls), before)

    def test_the_recruitment_service_refuses_unsigned_or_wrongly_signed_requests(self):
        c = self.fresh("c8direct")
        uid = self.user_id(c)
        direct = self.rapp.test_client()
        target = "/api/recruitment/players?preset=young"
        r = direct.get(target)
        self.assertEqual((r.status_code, r.get_json()), (401, {"error": "Missing or wrong signature"}))
        wrong = signing.sign(b"not-the-shared-secret-0123", str(uid), "GET", target)
        self.assertEqual(direct.get(target, headers=wrong).status_code, 401)
        as_service = signing.sign(service_pair.SECRET.encode(), "service", "GET", target)
        self.assertEqual(direct.get(target, headers=as_service).status_code, 401)
        other_target = signing.sign(service_pair.SECRET.encode(), str(uid), "GET", "/api/recruitment/players?preset=all")
        self.assertEqual(direct.get(target, headers=other_target).status_code, 401)
        good = signing.sign(service_pair.SECRET.encode(), str(uid), "GET", target)
        self.assertEqual(direct.get(target, headers=good).status_code, 200)
        body = json.dumps({"player_id": self.scored_player()}).encode()
        tampered = signing.sign(service_pair.SECRET.encode(), str(uid), "POST", "/api/recruitment/shortlist", b"{}")
        r = direct.post("/api/recruitment/shortlist", data=body, headers={**tampered, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM recruitment_shortlist WHERE user_id = ?", uid)[0][0], 0)

    def test_the_web_app_refuses_unsigned_internal_calls(self):
        c = self.fresh("c8internal")
        uid = self.user_id(c)
        web = self.app.test_client()
        pid = self.scored_player()
        self.assertEqual(web.get("/internal/squad").status_code, 401)
        self.assertEqual(web.get("/internal/catalogue").status_code, 401)
        self.assertEqual(web.get("/internal/recruitment/export?table=recruitment_scores").status_code, 401)
        r = c.post("/internal/squad/buy", json={"player_id": pid})            # a signed-in browser is not enough
        self.assertEqual(r.status_code, 401)
        body = json.dumps({"player_id": pid}).encode()
        wrong = signing.sign(b"not-the-shared-secret-0123", str(uid), "POST", "/internal/squad/buy", body)
        r = web.post("/internal/squad/buy", data=body, headers={**wrong, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM squad_players WHERE user_id = ?", uid)[0][0], 0)
        secret = service_pair.SECRET.encode()
        as_user = signing.sign(secret, str(uid), "GET", "/internal/catalogue")
        self.assertEqual(web.get("/internal/catalogue", headers=as_user).status_code, 403)       # the service's call
        as_service = signing.sign(secret, "service", "GET", "/internal/squad")
        self.assertEqual(web.get("/internal/squad", headers=as_service).status_code, 403)       # a manager's call
        nobody = signing.sign(secret, "999999", "GET", "/internal/squad")
        self.assertEqual(web.get("/internal/squad", headers=nobody).status_code, 404)
        squad = web.get("/internal/squad", headers=signing.sign(secret, str(uid), "GET", "/internal/squad")).get_json()
        self.assertEqual(squad, {"budget_left": 100.0, "squad_size": 0, "squad_complete": False, "player_ids": []})


# ================================================================================================ integration
class SameAnswersAsTheMonolith(unittest.TestCase):
    """The requests stored from the v6-C7d monolith (tests/fixtures/recruitment_v6C7d_results.json, made by
    tools/verification/record_c7d_recruitment_results.py in the v6-C7d tree), asked again through the web app."""

    def test_the_same_list_scatter_card_and_shortlist_as_v6C7d(self):
        stored = json.loads(STORED.read_text(encoding="utf-8"))
        volatile = set(stored["volatile_fields_removed"])
        with tempfile.TemporaryDirectory() as tmp:
            web_db, rdb = Path(tmp) / "t.db", Path(tmp) / "recruitment.db"
            seed_database(config.PLAYERS_CSV, web_db)
            src = FakeSource({"FIXTURE-synthetic-1": base.FULL_ROWS})
            web, rapp = service_pair.make_pair(web_db, rdb, lambda: src)
            rapp.extensions["recruitment_bootstrap"].ensure()
            self.assertEqual(sync_full(rdb, src)["status"], "done")
            c = web.test_client()
            c.post("/api/auth/register", json={"username": "integration", "password": "secret1",
                                               "club_name": "Integration FC"})
            self.assertEqual(len(stored["results"]), 11)
            for item in stored["results"]:
                with self.subTest(method=item["method"], path=item["path"]):
                    if item["body"] is None:
                        r = c.open(item["path"], method=item["method"])
                    else:
                        r = c.open(item["path"], method=item["method"], json=item["body"])
                    self.assertEqual(r.status_code, item["status"])
                    self.assertEqual(scrub(r.get_json(), volatile), item["json"])
            forwarded = [path.split("?")[0] for _m, path in web.to_recruitment.calls]
            self.assertTrue(forwarded and all(p.startswith("/api/recruitment/") for p in forwarded))


# ================================================================================================ failure
class RecruitmentDown(Split):
    def test_the_site_works_and_recruitment_says_unavailable(self):
        c = coach(self.app, "c8down")                                   # a manager with a full squad
        uid = self.user_id(c)
        pid = self.scored_player()
        c.post("/api/recruitment/shortlist", json={"player_id": pid, "note": "keep"})
        client = self.app.extensions["recruitment_client"]
        client._meta = (-1e9, {})
        self.app.to_recruitment.down = True                            # like: docker compose stop recruitment
        try:
            home = c.get("/")
            self.assertEqual(home.status_code, 302)
            self.assertEqual(status_of(c, home.headers["Location"]), 200)             # My Team (or the next match)
            for path in ("/api/squad", "/api/league", "/api/notifications", "/api/auth/me", "/squad.html",
                         "/league.html", "/recruitment.html", "/message.html", "/live.html"):
                self.assertEqual(status_of(c, path), 200, path)
            for path in ("/api/recruitment/players?preset=young", "/api/recruitment/shortlist", f"/api/recruitment/players/{pid}",
                         "/api/recruitment/scatter", "/api/recruitment/status", "/api/recruitment/meta"):
                r = c.get(path)
                self.assertEqual((r.status_code, r.get_json()), (503, UNAVAILABLE), path)   # no saved shortlist in it
            squad_before = self.sql("SELECT COUNT(*) FROM squad_players WHERE user_id = ?", uid)[0][0]
            r = c.post("/api/squad/sell", json={"player_id": c.get("/api/squad").get_json()["players"][0]["id"]})
            self.assertEqual(r.status_code, 200)                       # the squad still changes in the web app
            r = c.post("/api/recruitment/sign", json={"player_id": pid})
            self.assertEqual((r.status_code, r.get_json()), (503, UNAVAILABLE))
            self.assertEqual(self.sql("SELECT COUNT(*) FROM squad_players WHERE user_id = ?", uid)[0][0], squad_before - 1)
            self.assertEqual(c.get("/api/meta").get_json()["recruitment"],
                             {"available": False, "build": None, "configured": True})
        finally:
            self.app.to_recruitment.down = False
        items = self.get(c, "/api/recruitment/shortlist")["items"]      # started again: it recovers, nothing lost
        self.assertEqual([(i["player_id"], i["note"]) for i in items], [(pid, "keep")])

    def test_the_page_shows_the_message_and_hides_the_saved_shortlist(self):
        js = (ROOT / "frontend" / "js" / "recruitment.js").read_text(encoding="utf-8")
        self.assertIn("Recruitment is temporarily unavailable.", js)
        down = js[js.index("function showUnavailable()"):js.index("async function recover(")]
        for hidden in ('$("rc-view-players").hidden = true', '$("rc-view-shortlist").hidden = true',
                       '$("rc-sl-rows").replaceChildren()', 'document.querySelector(".rc-tabs").hidden = true'):
            self.assertIn(hidden, down)
        self.assertIn("err.status === 503", js)

    def test_a_secret_that_differs_reads_as_unavailable_and_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            web_db = Path(tmp) / "t.db"
            shutil.copy(self.web_db, web_db)
            web, rapp = service_pair.make_pair(web_db, Path(tmp) / "r.db", web_secret="a-different-secret-0123456789")
            c = web.test_client()
            c.post("/api/auth/register", json={"username": "c8mismatch", "password": "secret1", "club_name": "M FC"})
            with self.assertLogs("tfa.gateway", "ERROR") as logs:
                r = c.get("/api/recruitment/players")
            self.assertEqual((r.status_code, r.get_json()), (503, UNAVAILABLE))
            self.assertIn("TFA_INTERNAL_SECRET is the same", "\n".join(logs.output))
            self.assertNotIn("a-different-secret", "\n".join(logs.output))
            web2, _ = service_pair.make_pair(web_db, Path(tmp) / "r2.db", web_secret=None)    # not set at all
            c2 = web2.test_client()
            c2.post("/api/auth/login", json={"username": "c8mismatch", "password": "secret1"})
            self.assertEqual(c2.get("/api/recruitment/players").status_code, 503)
            self.assertEqual(web2.to_recruitment.calls, [])                                  # nothing was sent


# ================================================================================================ signing a player
class SignThroughTheWebApp(Split):
    def test_sign_from_recruitment_runs_squad_service_buy(self):
        c = self.fresh("c8sign")
        uid = self.user_id(c)
        pid = self.scored_player("Midfielder", 4.0)
        with mock.patch.object(squad_service, "buy", wraps=squad_service.buy) as buy:
            r = c.post("/api/recruitment/sign", json={"player_id": pid})
        self.assertEqual(r.status_code, 200)
        buy.assert_called_once()
        self.assertEqual(buy.call_args.args[1:], (uid, pid))
        data = r.get_json()
        self.assertEqual([p["id"] for p in data["players"]], [pid])           # the squad, as /api/squad/buy answers
        self.assertEqual(data["meta"]["label"], "cross-validated model estimate")
        self.assertEqual(self.sql("SELECT player_id FROM squad_players WHERE user_id = ?", uid), [(pid,)])
        self.assertEqual(self.get(c, f"/api/recruitment/players/{pid}")["fit"]["code"], "owned")
        self.assertTrue(any(path == "/internal/squad/buy" for _m, path in self.app.to_web.calls))

    def test_a_sign_that_breaks_a_rule_is_refused_with_the_same_message_as_before(self):
        c = self.fresh("c8rule")
        uid = self.user_id(c)
        pid = self.scored_player(min_price=5.0)
        self.sql("UPDATE users SET budget = 4.5 WHERE id = ?", uid)
        card = self.get(c, f"/api/recruitment/players/{pid}")
        via_recruitment = c.post("/api/recruitment/sign", json={"player_id": pid})
        direct = c.post("/api/squad/buy", json={"player_id": pid})
        self.assertEqual((via_recruitment.status_code, direct.status_code), (409, 409))
        self.assertEqual(via_recruitment.get_json()["error"], direct.get_json()["error"])
        self.assertEqual(via_recruitment.get_json()["error"], card["fit"]["reason"])
        self.assertIn("and you have 4.5M left", card["fit"]["reason"])
        self.sql("UPDATE users SET budget = 100 WHERE id = ?", uid)
        gks = [r[0] for r in self.sql("SELECT id FROM players WHERE role = 'Goalkeeper' ORDER BY price, id LIMIT 3")]
        for gk in gks[:2]:
            self.assertEqual(c.post("/api/recruitment/sign", json={"player_id": gk}).status_code, 200)
        third = c.post("/api/recruitment/sign", json={"player_id": gks[2]})
        self.assertEqual((third.status_code, third.get_json()["error"]), (409, "You already have 2 goalkeepers"))
        missing = c.post("/api/recruitment/sign", json={"player_id": 9999999})
        self.assertEqual((missing.status_code, missing.get_json()["error"]),
                         (404, c.post("/api/squad/buy", json={"player_id": 9999999}).get_json()["error"]))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM squad_players WHERE user_id = ?", uid)[0][0], 2)

    def test_the_recruitment_service_never_writes_a_squad(self):
        rc = sqlite3.connect(self.db)
        try:
            tables = {r[0] for r in rc.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            rc.close()
        self.assertFalse(tables & {"users", "squad_players", "lineups"})
        for path in (ROOT / "recruitment").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"(INSERT INTO|UPDATE|DELETE FROM)\s+(squad_players|users|lineups)\b", text),
                              path.name)


# ================================================================================================ the one-time copy
class OneTimeCopy(unittest.TestCase):
    """A football.db that holds recruitment rows, as builds up to v6-C7d kept them, is copied once into recruitment.db
    through the web app's export: every row and id kept, football.db unchanged, the copy all-or-nothing."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.legacy = tmp / "football_v6C7d.db"                    # stands for the owner's football.db
        seed_database(config.PLAYERS_CSV, cls.legacy)
        # Make the recruitment rows the way the monolith did (a done sync, a refused one, shortlists with notes), in a
        # scratch recruitment.db, then put them into football.db's own recruitment tables (same columns).
        scratch = tmp / "scratch_recruitment.db"
        src = FakeSource({"FIXTURE-synthetic-1": base.FULL_ROWS})
        web, rapp = service_pair.make_pair(cls.legacy, scratch, lambda: src)
        rapp.extensions["recruitment_bootstrap"].ensure()
        assert sync_full(scratch, src)["status"] == "done"
        cut = base.versioned(base.FULL_ROWS[:4000], "FIXTURE-cut", "2026-05-01T00:00:00")
        assert sync_full(scratch, FakeSource({"FIXTURE-cut": cut}))["status"] == "refused"
        for name in ("legacy_a", "legacy_b"):
            c = web.test_client()
            c.post("/api/auth/register", json={"username": name, "password": "secret1", "club_name": f"{name} FC"})
            ids = [r["player_id"] for r in c.get("/api/recruitment/players?preset=young").get_json()["rows"][:3]]
            for i, pid in enumerate(ids):
                c.post("/api/recruitment/shortlist", json={"player_id": pid, "note": f"{name} note {i} – ü"})
        conn = sqlite3.connect(cls.legacy)
        try:
            conn.execute("ATTACH DATABASE ? AS scratch", (str(scratch),))
            for table, columns in LEGACY_TABLES.items():
                cols = ", ".join(columns)
                conn.execute(f"INSERT INTO main.{table}({cols}) SELECT {cols} FROM scratch.{table}")
            conn.commit()
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rows(self, db, table):
        conn = sqlite3.connect(db)
        try:
            return conn.execute(f"SELECT {', '.join(LEGACY_TABLES[table])} FROM {table} ORDER BY rowid").fetchall()
        finally:
            conn.close()

    def copy_of_football_db(self, tmp):
        path = Path(tmp) / "football.db"
        shutil.copy(self.legacy, path)
        return path

    def test_every_score_and_shortlist_row_is_copied_and_football_db_keeps_its_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            football = self.copy_of_football_db(tmp)
            before = {t: self.rows(football, t) for t in LEGACY_TABLES}
            self.assertEqual(len(before["recruitment_scores"]), 18719)
            self.assertEqual(len(before["recruitment_shortlist"]), 6)
            self.assertEqual(len(before["recruitment_versions"]), 1)
            self.assertEqual(len(before["recruitment_syncs"]), 2)
            rdb = Path(tmp) / "recruitment.db"
            web, rapp = service_pair.make_pair(football, rdb)
            rapp.extensions["recruitment_bootstrap"].ensure()
            for table in LEGACY_TABLES:
                self.assertEqual(self.rows(rdb, table), before[table], table)          # every row, every id, as it was
                self.assertEqual(self.rows(football, table), before[table], table)     # football.db keeps them
            conn = sqlite3.connect(rdb)
            record = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'legacy_copy'").fetchone()[0])
            conn.close()
            self.assertEqual(record["rows"], {t: len(before[t]) for t in LEGACY_TABLES})
            conn = sqlite3.connect(football)
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            conn.close()
            self.assertEqual(meta["schema_version"], "12")                   # v6-C8c: schema 12
            self.assertIn("moved to the recruitment service", meta["recruitment_tables"])
            c = web.test_client()                                   # a coach finds his shortlist and notes again
            c.post("/api/auth/login", json={"username": "legacy_a", "password": "secret1"})
            items = c.get("/api/recruitment/shortlist").get_json()["items"]
            self.assertEqual(sorted(i["note"] for i in items), [f"legacy_a note {i} – ü" for i in range(3)])
            self.assertEqual(c.get("/api/recruitment/players?preset=all").get_json()["total"], 18719)
            again = len(web.to_web.calls)
            rapp.extensions["recruitment_bootstrap"].ensure()       # only once
            self.assertEqual(len(web.to_web.calls), again)

    def test_the_copy_is_all_or_nothing_and_is_tried_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            football = self.copy_of_football_db(tmp)
            rdb = Path(tmp) / "recruitment.db"
            web, rapp = service_pair.make_pair(football, rdb)
            real = web.to_web.__call__
            seen = {"export": 0}

            def flaky(method, url, headers, body, timeout):
                if "/internal/recruitment/export" in url:
                    seen["export"] += 1
                    if seen["export"] == 4:                         # the web app stops in the middle of the copy
                        raise ConnectionResetError(104, "Connection reset by peer")
                return real(method, url, headers, body, timeout)
            rapp.extensions["recruitment_webapp"].transport = flaky
            with self.assertRaises(Unavailable):
                rapp.extensions["recruitment_bootstrap"].ensure()
            for table in LEGACY_TABLES:
                self.assertEqual(self.rows(rdb, table), [], table)                    # nothing half-copied
            rapp.extensions["recruitment_webapp"].transport = real
            rapp.extensions["recruitment_bootstrap"].ensure()                         # tried again: complete
            for table in LEGACY_TABLES:
                self.assertEqual(self.rows(rdb, table), self.rows(football, table), table)

    def test_nothing_is_copied_into_a_recruitment_db_that_already_has_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            football = self.copy_of_football_db(tmp)
            rdb = Path(tmp) / "recruitment.db"
            from recruitment.db import prepare
            prepare(rdb)
            conn = sqlite3.connect(rdb)
            conn.execute("INSERT INTO recruitment_shortlist(user_id, player_id, note) VALUES (1, 1, 'restored')")
            conn.commit()
            conn.close()
            web, rapp = service_pair.make_pair(football, rdb)
            rapp.extensions["recruitment_bootstrap"].ensure()
            self.assertEqual([r[3] for r in self.rows(rdb, "recruitment_shortlist")], ["restored"])     # nothing added
            self.assertEqual(self.rows(rdb, "recruitment_scores"), [])
            conn = sqlite3.connect(rdb)
            record = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'legacy_copy'").fetchone()[0])
            conn.close()
            self.assertEqual((record["copied"], record["reason"]), (False, "recruitment.db already had recruitment rows"))

    def test_a_sync_left_running_is_copied_as_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            football = self.copy_of_football_db(tmp)
            conn = sqlite3.connect(football)
            conn.execute("INSERT INTO recruitment_syncs(source, status, stage) VALUES ('databricks', 'running', 'reading')")
            conn.commit()
            conn.close()
            rdb = Path(tmp) / "recruitment.db"
            web, rapp = service_pair.make_pair(football, rdb)
            rapp.extensions["recruitment_bootstrap"].ensure()
            conn = sqlite3.connect(rdb)
            last = conn.execute("SELECT status, error_message FROM recruitment_syncs ORDER BY id DESC LIMIT 1").fetchone()
            conn.close()
            self.assertEqual(last, ("failed", "Interrupted by a server restart."))


# ================================================================================================ catalogue, builds
class CatalogueAndBuilds(Split):
    def test_the_catalogue_copy_follows_the_web_app(self):
        c = self.fresh("c8cat")
        pid = self.scored_player("Defender", 4.0)
        before = self.get(c, f"/api/recruitment/players/{pid}")["player"]["name"]
        with tempfile.TemporaryDirectory() as tmp:
            web_db = Path(tmp) / "renamed.db"
            shutil.copy(self.web_db, web_db)
            conn = sqlite3.connect(web_db)
            conn.execute("UPDATE players SET name = name || ' Jr' WHERE id = ?", (pid,))   # a new dataset, say
            conn.commit()
            conn.close()
            web2 = create_web_app(db_path=web_db, auto_seed=False, recruitment_transport=self.app.to_recruitment,
                                  internal_secret=service_pair.SECRET, recruitment_url="http://recruitment.test")
            old_web = self.app.to_web.app
            self.app.to_web.app = web2                          # the recruitment service now talks to the new web app
            try:
                c2 = web2.test_client()
                r = c2.post("/api/auth/register", json={"username": "c8catcopy", "password": "secret1", "club_name": "C FC"})
                self.assertEqual(r.status_code, 201)
                r2 = c2.get(f"/api/recruitment/players/{pid}")
                self.assertEqual(r2.status_code, 200, r2.get_data(as_text=True)[:300])
                self.assertEqual(r2.get_json()["player"]["name"], before + " Jr")
            finally:
                self.app.to_web.app = old_web
        self.get(c, "/api/recruitment/players?preset=young")    # the old web app's fingerprint: copied back
        self.assertEqual(self.get(c, f"/api/recruitment/players/{pid}")["player"]["name"], before)

    def test_both_builds_show_in_meta_and_the_footer(self):
        self.assertEqual(config.BUILD, "v6-C8c")                 # v6-C8c: the web app's build (Recruitment unchanged)
        self.assertEqual(rconfig.BUILD, "v6-C8")
        c = self.fresh("c8meta")
        self.app.extensions["recruitment_client"]._meta = (-1e9, {})
        meta = c.get("/api/meta").get_json()
        self.assertEqual((meta["build"], meta["recruitment"]), ("v6-C8c", {"available": True, "build": "v6-C8",
                                                                          "configured": True}))
        r = c.get("/api/recruitment/meta")
        self.assertEqual((r.get_json()["service"], r.get_json()["build"]), ("recruitment", "v6-C8"))
        self.assertEqual(r.headers["X-TFA-Build"], "v6-C8")
        self.assertIn("model_version", r.get_json()["meta"])
        public = self.rapp.test_client()
        self.assertEqual(public.get("/api/meta").get_json()["build"], "v6-C8")
        self.assertEqual(public.get("/healthz").get_json()["ok"], True)
        self.assertEqual(self.app.test_client().get("/healthz").get_json(), {"ok": True, "service": "main",
                                                                            "build": "v6-C8c"})
        page = (ROOT / "frontend" / "recruitment.html").read_text(encoding="utf-8")
        self.assertIn('<p class="build-tag">Build v6-C8c</p>', page)
        self.assertIn('id="rc-service-build"', page)
        self.assertIn("Recruitment service build ${meta.build}", (ROOT / "frontend" / "js" / "recruitment.js").read_text())

    def test_without_a_secret_the_web_app_starts_and_asks_nobody(self):
        with tempfile.TemporaryDirectory() as tmp:
            web_db = Path(tmp) / "t.db"
            shutil.copy(self.web_db, web_db)
            calls = []
            app = create_web_app(db_path=web_db, auto_seed=False, internal_secret=None,
                                 recruitment_transport=lambda *a: calls.append(a))
            meta = app.test_client().get("/api/meta").get_json()
            self.assertEqual(meta["recruitment"], {"available": False, "build": None, "configured": False})
            self.assertEqual(calls, [])


# ================================================================================================ the rules of the split
def imported_modules(folder: Path):
    found = {}
    for path in folder.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names.add(node.module.split(".")[0])
        found[path.relative_to(ROOT).as_posix()] = names
    return found


class Boundaries(unittest.TestCase):
    def test_no_shared_imports_except_the_signing_helper(self):
        for name, mods in imported_modules(ROOT / "recruitment").items():
            self.assertNotIn("backend", mods, name)
            self.assertNotIn("tests", mods, name)
        for name, mods in imported_modules(ROOT / "backend").items():
            self.assertNotIn("recruitment", mods, name)
        for name, mods in imported_modules(ROOT / "shared").items():
            self.assertFalse(mods & {"backend", "recruitment", "flask"}, name)
        self.assertEqual(sorted(p.name for p in (ROOT / "shared").glob("*.py")), ["__init__.py", "signing.py"])
        self.assertFalse((ROOT / "backend" / "recruitment").exists())
        self.assertFalse((ROOT / "backend" / "api_recruitment.py").exists())

    def test_each_service_names_only_its_own_database(self):
        """Each service's database path comes from its own variable; neither names the other's."""
        for path in (ROOT / "recruitment").glob("*.py"):                 # the service's code (not its tests)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn('"TFA_DB"', text, path.name)
            self.assertNotIn('"backend"', text, path.name)
        self.assertIn('"TFA_RECRUITMENT_DB"', (ROOT / "recruitment" / "config.py").read_text())
        for path in (ROOT / "backend").rglob("*.py"):
            self.assertNotIn("TFA_RECRUITMENT_DB", path.read_text(encoding="utf-8"), path.name)
        self.assertIn('"TFA_DB"', (ROOT / "backend" / "config.py").read_text())

    def test_docker_files(self):
        main = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        rec = (ROOT / "recruitment" / "Dockerfile").read_text(encoding="utf-8")
        for text, own, port in ((main, ("backend/", "frontend/", "dataset/", "run.py", "shared/"), "5000"),
                                (rec, ("recruitment/", "shared/"), "5001")):
            self.assertRegex(text, r"(?m)^FROM python:3\.12-slim$")
            self.assertRegex(text, r"(?m)^USER tfa$")
            self.assertIn("useradd", text)
            self.assertRegex(text, r"pip install -r requirements\.txt")
            self.assertNotRegex(text, r"(?m)^COPY \. ")
            copied = re.findall(r"(?m)^COPY (\S+)", text)
            for item in copied:
                self.assertFalse(re.search(r"\.db$|secret_key|\.env|__pycache__", item), item)
            for item in own:
                self.assertIn(item, copied)
            self.assertIn(f"EXPOSE {port}", text)
        self.assertNotIn("recruitment/", re.findall(r"(?m)^COPY (\S+)", main))
        self.assertNotIn("backend/", re.findall(r"(?m)^COPY (\S+)", rec))
        ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
        for item in (".venv", "*.db", "secret_key", ".env", "__pycache__", "tests/", "docs/"):
            self.assertIn(item, ignore)

    def test_compose_file_and_secrets_only_from_the_environment(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        services = re.search(r"(?ms)^services:\n(.*?)^volumes:", text).group(1)
        blocks = dict(re.findall(r"(?ms)^  (\w+):\n(.*?)(?=^  \w+:\n|\Z)", services))
        self.assertEqual(sorted(blocks), ["main", "recruitment"])
        for name in ("DATABRICKS_HOST", "DATABRICKS_HTTP_PATH", "DATABRICKS_TOKEN", "RECRUITMENT_TABLE"):
            self.assertRegex(blocks["recruitment"], rf'{name}: "\$\{{{name}[:}}]')
            self.assertNotIn(name, blocks["main"])
        for block in blocks.values():
            self.assertRegex(block, r'TFA_INTERNAL_SECRET: "\$\{TFA_INTERNAL_SECRET:\?')
            self.assertIn("networks:\n      - tfa", block)
        self.assertIn('TFA_RECRUITMENT_URL: "http://recruitment:5001"', blocks["main"])
        self.assertIn('TFA_MAIN_URL: "http://main:5000"', blocks["recruitment"])
        self.assertIn("depends_on:\n      - recruitment", blocks["main"])
        self.assertIn("main-data:/app/data", blocks["main"])
        self.assertIn("recruitment-data:/app/data", blocks["recruitment"])
        self.assertRegex(text, r"(?m)^volumes:\n  main-data:.*\n  recruitment-data:")
        self.assertRegex(text, r"(?m)^networks:\n  tfa:")
        for line in text.splitlines():                          # every environment value is plain or from ${...}
            m = re.match(r"\s+(\w*(?:TOKEN|SECRET)\w*): (.*)$", line)
            if m:
                self.assertTrue(m.group(2).startswith('"${'), line)


if __name__ == "__main__":
    unittest.main()
