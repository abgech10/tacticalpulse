"""Chunk 6B: player card, squad fit (shared can-sign check), shortlist, scatter plot, signing, wording."""
import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend import config
from backend.db.seed_from_csv import seed_database
from recruitment import service as S                              # v6-C8: the recruitment service's package
from recruitment import store, sync
from recruitment.source import FakeSource
from tests import service_pair
from tests import test_recruitment as base
from tests.service_pair import create_app                         # v6-C8: the web app + the recruitment service
from tests.test_championships import coach

BANNED = ("bargain", "guaranteed", "steal", "sure thing")


def setUpModule():
    base.setUpModule()                       # builds the full-size synthetic fixture once (base.FULL_ROWS)


def tearDownModule():
    base.tearDownModule()


class Db(unittest.TestCase):
    """A seeded database with the full-size fixture synced (version FIXTURE-synthetic-1)."""

    @classmethod
    def setUpClass(cls):
        # v6-C8: cls.db is the recruitment service's database, cls.web_db the web app's (see test_recruitment.WithDb)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.web_db = Path(cls.tmp.name) / "t.db"
        cls.db = Path(cls.tmp.name) / "recruitment.db"
        seed_database(config.PLAYERS_CSV, cls.web_db)
        service_pair.register(cls.db, cls.web_db)
        cls.box = {"src": FakeSource({"FIXTURE-synthetic-1": base.FULL_ROWS})}
        cls.app = create_app(db_path=cls.db, auto_seed=False, recruitment_source=lambda: cls.box["src"])
        cls.rapp = cls.app.recruitment_app
        cls.sync_now(cls.box["src"])

    @classmethod
    def sync_now(cls, src):
        conn = base.store_conn(cls.db)
        try:
            job_id, created = store.start_job(conn, None, src.kind)
            assert created
        finally:
            conn.close()
        return sync.run(cls.db, job_id, src, 10)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def sql(self, q, *args):
        # v6-C8: the recruitment service's database, with the web app's attached for users and squad_players
        # (players resolves to recruitment.db's copy of the catalogue: the same rows)
        conn = sqlite3.connect(self.db)
        conn.execute("ATTACH DATABASE ? AS web", (str(self.web_db),))
        try:
            out = conn.execute(q, args).fetchall()
            conn.commit()
            return out
        finally:
            conn.close()

    _n = [0]

    def fresh(self, prefix="sc"):
        """A new coach with an empty squad."""
        self._n[0] += 1
        c = self.app.test_client()
        r = c.post("/api/auth/register", json={"username": f"{prefix}{self._n[0]}", "password": "secret1",
                                               "club_name": f"{prefix}{self._n[0]} FC"})
        self.assertIn(r.status_code, (200, 201))
        return c

    def user_id(self, c):
        return c.get("/api/auth/me").get_json()["user"]["id"]

    def get(self, c, path):
        r = c.get(path)
        self.assertEqual(r.status_code, 200, (path, r.get_data(as_text=True)[:300]))
        data = base.strict(r.data)
        self.assertEqual(data["meta"]["label"], "cross-validated model estimate")
        for key in ("model_version", "scored_at", "source"):
            self.assertIn(key, data["meta"])
        return data

    def scored_player(self, role=None, min_price=0.0, exclude=()):
        q = ("SELECT p.id FROM players p JOIN recruitment_scores s ON s.player_id = p.id WHERE s.gap_pct IS NOT NULL "
             "AND p.price >= ?" + (" AND p.role = ?" if role else "") + " ORDER BY p.id")
        rows = [r[0] for r in self.sql(q, *([min_price] + ([role] if role else [])))]
        return next(r for r in rows if r not in exclude)

    def clone(self, c):
        other = self.app.test_client()
        other.set_cookie("session", c.get_cookie("session").value)
        return other


class SquadFit(Db):
    """The card's Sign check and the buy endpoint give the same message for every rule (rules unchanged)."""

    def same_message(self, c, player_id, code, buy_status=409):
        card = self.get(c, f"/api/recruitment/players/{player_id}")
        self.assertFalse(card["fit"]["ok"])
        self.assertEqual(card["fit"]["code"], code)
        r = c.post("/api/squad/buy", json={"player_id": player_id})
        self.assertEqual(r.status_code, buy_status)
        self.assertEqual(r.get_json()["error"], card["fit"]["reason"])
        return card["fit"]["reason"]

    def test_ok_then_owned(self):
        c = self.fresh()
        pid = self.scored_player("Midfielder", 4.0)
        card = self.get(c, f"/api/recruitment/players/{pid}")
        self.assertEqual(card["fit"], {"ok": True, "code": None, "reason": None})
        self.assertEqual(c.post("/api/squad/buy", json={"player_id": pid}).status_code, 200)
        self.assertIn("already in your squad", self.same_message(c, pid, "owned"))

    def test_role_full(self):
        c = self.fresh()
        gks = [r[0] for r in self.sql("SELECT id FROM players WHERE role = 'Goalkeeper' ORDER BY price, id LIMIT 3")]
        for gk in gks[:2]:
            self.assertEqual(c.post("/api/squad/buy", json={"player_id": gk}).status_code, 200)
        self.assertEqual(self.same_message(c, gks[2], "role_full"), "You already have 2 goalkeepers")

    def test_club_limit(self):
        c = self.fresh()
        club = self.sql("SELECT team_id FROM players GROUP BY team_id HAVING SUM(role = 'Defender') >= 2 "
                        "AND SUM(role = 'Midfielder') >= 2 ORDER BY team_id LIMIT 1")[0][0]
        defs = [r[0] for r in self.sql("SELECT id FROM players WHERE team_id = ? AND role = 'Defender' ORDER BY price LIMIT 2", club)]
        mids = [r[0] for r in self.sql("SELECT id FROM players WHERE team_id = ? AND role = 'Midfielder' ORDER BY price LIMIT 2", club)]
        for pid in defs + mids[:1]:
            self.assertEqual(c.post("/api/squad/buy", json={"player_id": pid}).status_code, 200)
        self.assertIn("You already have 3 players from", self.same_message(c, mids[1], "club_limit"))

    def test_budget_and_reserve(self):
        c = self.fresh()
        uid = self.user_id(c)
        pid = self.scored_player(min_price=5.0)
        self.sql("UPDATE users SET budget = 4.5 WHERE id = ?", uid)
        self.assertIn("and you have 4.5M left", self.same_message(c, pid, "budget"))
        self.sql("UPDATE users SET budget = 64.0 WHERE id = ?", uid)        # 16 places x 4.0M floor
        self.assertIn("more players", self.same_message(c, pid, "reserve"))

    def test_not_found(self):
        c = self.fresh()
        self.assertEqual(c.get("/api/recruitment/players/9999999").status_code, 404)
        from backend.db.database import connect
        from backend.services.squad_service import can_sign
        conn = connect(self.web_db)                                # v6-C8: the web app's database
        try:
            fit = can_sign(conn, self.user_id(c), 9999999)
        finally:
            conn.close()
        r = c.post("/api/squad/buy", json={"player_id": 9999999})
        self.assertEqual((fit["code"], r.status_code, r.get_json()["error"]), ("not_found", 404, fit["reason"]))


class Signing(Db):
    def test_ten_simultaneous_signs_buy_once(self):
        c = self.fresh("sign")
        uid = self.user_id(c)
        pid = self.scored_player("Defender", 5.0)
        price = self.sql("SELECT price FROM players WHERE id = ?", pid)[0][0]
        codes = []
        def go():
            codes.append(self.clone(c).post("/api/squad/buy", json={"player_id": pid}).status_code)
        threads = [threading.Thread(target=go) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertNotIn(500, codes)
        self.assertEqual(sorted(codes), [200] + [409] * 9)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM squad_players WHERE user_id = ?", uid)[0][0], 1)
        self.assertAlmostEqual(self.sql("SELECT budget FROM users WHERE id = ?", uid)[0][0], round(100 - price, 1))


class Shortlist(Db):
    def test_add_repeat_note_remove_and_isolation(self):
        a, b = self.fresh("sla"), self.fresh("slb")
        pid = self.scored_player("Midfielder", 4.0)
        note = '<script>alert("x")</script> & <b>bold</b>'
        r = a.post("/api/recruitment/shortlist", json={"player_id": pid, "note": note})
        self.assertEqual(r.status_code, 201)
        data = base.strict(r.data)
        self.assertTrue(data["created"])
        self.assertEqual(data["items"][0]["note"], note)                 # stored and returned as data, unchanged
        r = a.post("/api/recruitment/shortlist", json={"player_id": pid, "note": "second"})
        self.assertEqual((r.status_code, r.get_json()["created"]), (200, False))   # adding twice is a no-op
        self.assertEqual(self.sql("SELECT note FROM recruitment_shortlist WHERE player_id = ?", pid), [(note,)])
        self.assertEqual(a.put(f"/api/recruitment/shortlist/{pid}", json={"note": "watch him"}).get_json()["items"][0]["note"],
                         "watch him")
        # another coach cannot see or change it
        self.assertEqual(self.get(b, "/api/recruitment/shortlist")["items"], [])
        self.assertEqual(b.delete(f"/api/recruitment/shortlist/{pid}", json={}).status_code, 404)
        self.assertEqual(b.put(f"/api/recruitment/shortlist/{pid}", json={"note": "x"}).status_code, 404)
        self.assertEqual(len(self.get(a, "/api/recruitment/shortlist")["items"]), 1)
        card = self.get(a, f"/api/recruitment/players/{pid}")
        self.assertEqual((card["shortlist"]["on"], card["shortlist"]["note"]), (True, "watch him"))
        self.assertFalse(self.get(b, f"/api/recruitment/players/{pid}")["shortlist"]["on"])
        self.assertEqual(a.delete(f"/api/recruitment/shortlist/{pid}", json={}).status_code, 200)
        self.assertEqual(a.delete(f"/api/recruitment/shortlist/{pid}", json={}).status_code, 404)
        self.assertEqual(self.get(a, "/api/recruitment/shortlist")["summary"]["players"], 0)

    def test_validation(self):
        c = self.fresh("slv")
        pid = self.scored_player()
        for body, status in (({"player_id": pid, "note": "x" * 201}, 400), ({"player_id": pid, "note": 5}, 400),
                             ({"player_id": "7"}, 400), ({"player_id": True}, 400), ({"player_id": 0}, 400),
                             ({"player_id": 9999999}, 404), ({}, 400)):
            self.assertEqual(c.post("/api/recruitment/shortlist", json=body).status_code, status, body)
        self.assertEqual(c.post("/api/recruitment/shortlist", json={"player_id": pid, "note": "x" * 200}).status_code, 201)

    def test_ten_simultaneous_adds_make_one_row(self):
        c = self.fresh("slt")
        pid = self.scored_player("Attacker", 4.0)
        codes = []
        def go():
            codes.append(self.clone(c).post("/api/recruitment/shortlist", json={"player_id": pid}).status_code)
        threads = [threading.Thread(target=go) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertNotIn(500, codes)
        self.assertEqual(sorted(codes), [200] * 9 + [201])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM recruitment_shortlist WHERE player_id = ? AND user_id = ?",
                                  pid, self.user_id(c))[0][0], 1)

    def test_summary_and_signed_players(self):
        c = self.fresh("sls")
        ids = [self.scored_player("Defender", 4.0), self.scored_player("Midfielder", 4.0)]
        for pid in ids:
            c.post("/api/recruitment/shortlist", json={"player_id": pid})
        s = self.get(c, "/api/recruitment/shortlist")["summary"]
        prices = dict(self.sql(f"SELECT id, price FROM players WHERE id IN ({ids[0]}, {ids[1]})"))
        gaps = self.sql(f"SELECT SUM(model_value_eur - market_value_eur) FROM recruitment_scores WHERE player_id IN ({ids[0]}, {ids[1]})")[0][0]
        self.assertEqual((s["players"], s["to_sign"], s["budget_left"]), (2, 2, 100.0))
        self.assertAlmostEqual(s["squad_price_to_sign"], round(sum(prices.values()), 1))
        self.assertAlmostEqual(s["combined_gap_eur"], gaps, places=2)
        self.assertEqual(c.post("/api/squad/buy", json={"player_id": ids[0]}).status_code, 200)
        after = self.get(c, "/api/recruitment/shortlist")
        self.assertEqual((after["summary"]["to_sign"], after["summary"]["in_squad"]), (1, 1))
        self.assertAlmostEqual(after["summary"]["budget_left"], round(100 - prices[ids[0]], 1))
        self.assertTrue(next(i for i in after["items"] if i["player_id"] == ids[0])["in_squad"])


class CardAndScatter(Db):
    def test_card_and_similar_players(self):
        c = self.fresh("card")
        pid = self.scored_player("Midfielder", 6.0)
        card = self.get(c, f"/api/recruitment/players/{pid}")
        p = card["player"]
        self.assertTrue(p["scored"])
        self.assertTrue(p["sentence"].startswith("The model values him") or "matches" in p["sentence"])
        sims = card["similar"]
        self.assertTrue(0 < len(sims) <= S.SIMILAR_MAX)
        for s in sims:
            self.assertNotEqual(s["player_id"], pid)
            self.assertEqual((s["cluster_id"], s["role"]), (p["cluster_id"], p["role"]))
            self.assertLessEqual(abs(s["age"] - p["age"]), S.SIMILAR_AGE_GAP)
        diffs = [abs(s["overall"] - p["overall"]) for s in sims]
        self.assertEqual(diffs, sorted(diffs))
        best = self.sql("SELECT MIN(ABS(p.overall - ?)) FROM players p JOIN recruitment_scores s ON s.player_id = p.id "
                        "WHERE s.cluster_id = ? AND p.role = ? AND ABS(p.age - ?) <= 2 AND p.id != ?",
                        p["overall"], p["cluster_id"], p["role"], p["age"], pid)[0][0]
        self.assertEqual(diffs[0], best)

    def test_scatter_sample_is_deterministic_and_keeps_page_and_shortlist(self):
        c = self.fresh("sct")
        short = [r[0] for r in self.sql("SELECT player_id FROM recruitment_scores WHERE gap_pct IS NOT NULL ORDER BY player_id DESC LIMIT 3")]
        for pid in short:
            c.post("/api/recruitment/shortlist", json={"player_id": pid})
        q = "/api/recruitment/scatter?preset=all&max_price=&page=3"
        t = time.perf_counter()
        a = self.get(c, q)
        took = time.perf_counter() - t
        b = self.get(c, q)
        self.assertEqual(a["points"], b["points"])                     # deterministic
        listed = self.get(c, q.replace("scatter", "players"))
        plottable = self.sql("SELECT COUNT(*) FROM recruitment_scores WHERE gap_pct IS NOT NULL AND market_value_eur > 0")[0][0]
        self.assertEqual(a["total"], plottable)
        self.assertTrue(a["sampled"])
        self.assertEqual(a["plotted"], S.SCATTER_MAX_POINTS)
        self.assertEqual(a["no_market"], listed["total"] - plottable)
        ids = {pt["id"] for pt in a["points"]}
        page_ids = {r["player_id"] for r in listed["rows"] if not r["no_market_price"]}
        self.assertTrue(page_ids <= ids and set(short) <= ids)
        self.assertTrue(all(pt["x"] > 0 and pt["y"] > 0 for pt in a["points"]))
        self.assertEqual({pt["id"] for pt in a["points"] if pt["s"]}, set(short))
        print(f"\n[timing] scatter request (18,707 plottable players -> 3,000 points): {took * 1000:.0f} ms")

    def test_small_set_is_not_sampled(self):
        c = self.fresh("scs")
        d = self.get(c, "/api/recruitment/scatter?preset=young")
        listed = self.get(c, "/api/recruitment/players?preset=young")
        self.assertFalse(d["sampled"])
        self.assertEqual(d["plotted"], d["total"])
        self.assertEqual(d["total"], listed["total"])                  # young talents always have a market price

    def test_signed_out_and_json(self):
        anon = self.app.test_client()
        for method, path in (("get", "/api/recruitment/players/1"), ("get", "/api/recruitment/scatter"),
                             ("get", "/api/recruitment/shortlist"), ("post", "/api/recruitment/shortlist"),
                             ("put", "/api/recruitment/shortlist/1"), ("delete", "/api/recruitment/shortlist/1")):
            r = getattr(anon, method)(path, json={})
            self.assertEqual(r.status_code, 401, path)


class NoScoreInThisVersion(Db):
    def test_shortlisted_player_without_a_score_stays_marked(self):
        c = self.fresh("nsc")
        pid = self.scored_player("Attacker", 4.0)
        sofifa = self.sql("SELECT sofifa_id FROM players WHERE id = ?", pid)[0][0]
        c.post("/api/recruitment/shortlist", json={"player_id": pid, "note": "keep"})
        v2 = base.versioned([r for r in base.FULL_ROWS if int(r["sofifa_id"]) != sofifa], "FIXTURE-synthetic-2", "2026-11-20")
        self.box["src"] = FakeSource({"FIXTURE-synthetic-1": base.FULL_ROWS, "FIXTURE-synthetic-2": v2})
        self.assertEqual(self.sync_now(self.box["src"])["status"], "done")
        sl = self.get(c, "/api/recruitment/shortlist")
        item = sl["items"][0]
        self.assertEqual((item["player_id"], item["scored"], item["note"]), (pid, False, "keep"))
        self.assertIn("No score", item["sentence"])
        self.assertEqual(sl["summary"]["no_score"], 1)
        card = self.get(c, f"/api/recruitment/players/{pid}")
        self.assertEqual((card["player"]["scored"], card["similar"]), (False, []))
        self.assertEqual(card["meta"]["model_version"], "FIXTURE-synthetic-2")


class Wording(unittest.TestCase):
    def test_no_promises_and_no_html_injection(self):
        root = Path(__file__).resolve().parents[1] / "frontend"
        for name in ("recruitment.html", "js/recruitment.js"):
            text = (root / name).read_text(encoding="utf-8").lower()
            for word in BANNED:
                self.assertNotIn(word, text, f"'{word}' in {name}")
        js = (root / "js/recruitment.js").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"innerHTML|outerHTML|insertAdjacentHTML", js))     # notes are shown as text


if __name__ == "__main__":
    unittest.main()
